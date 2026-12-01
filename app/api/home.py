"""
Головний екран: стан, кроки знайомства, наступні дії, рішення щодо кроків і статичні відповіді.
"""
from dataclasses import asdict
from datetime import date, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, get_today
from app.content.quick_answers import QUICK_ANSWERS
from app.models.user import User
from app.models.user_step_state import UserStepState
from app.services import home_context
from app.services.next_actions import ALLOWED_STATUSES, compute_next_actions, onboarding_complete, onboarding_steps

router = APIRouter(tags=["home"])

# На скільки днів «Не зараз» ховає крок, якщо until не передано.
DEFAULT_DISMISS_DAYS = 7


def _action_body(action) -> dict:
    """Дія у форматі відповіді: усі поля dataclass, secondary — {label, status} або null."""
    return asdict(action)


@router.get("/home")
async def home(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    today: date = Depends(get_today),
):
    """Повертає дані головного екрана; лише читає дані.

    summary — загальний борг (грн, за журналом боргів), due_this_month і
    paid_this_month (грн, за планом чинної версії на поточний місяць; null без
    чинного плану), payoff_date (YYYY-MM за чинною версією або null); summary —
    null, поки немає активних боргів. onboarding — {done, total, steps} по
    застосовних кроках (done — виконані або пропущені), null, коли виконано
    обов'язкові кроки (борги або «боргів немає», прийнятий план). actions —
    дії за спаданням priority; secondary — єдина додаткова кнопка картки
    ({label, status} для POST /steps/{key}) або null. quick_questions —
    фіксовані питання для GET /quick-answers/{key}. has_plan — чи є
    прийнятий план або чернетка плану. Якщо один із блоків
    (план-факт, неузгоджені місяці, спроможність, загальний борг) не
    обчислився, його дані порожні, а відповідь — 200.
    """
    data = await home_context.build_home_data(db, current_user.id, today)
    ctx = data.context
    onboarding = None
    if not onboarding_complete(ctx):
        steps = onboarding_steps(ctx)
        onboarding = {
            "done": sum(1 for s in steps if s.status in ("done", "skipped")),
            "total": len(steps),
            "steps": [asdict(s) for s in steps],
        }
    return {
        "summary": data.summary,
        "onboarding": onboarding,
        "actions": [_action_body(a) for a in compute_next_actions(ctx)],
        "quick_questions": [{"key": key, "label": label} for key, (label, _) in QUICK_ANSWERS.items()],
        "has_plan": data.has_plan,
    }


class StepRequest(BaseModel):
    """Тіло запиту рішення щодо кроку."""
    status: Literal["skipped", "declared_none", "seen", "dismissed"]
    until: Optional[date] = None


@router.post("/steps/{step_key}")
async def set_step(
    step_key: str,
    request: StepRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    today: date = Depends(get_today),
):
    """Зберігає рішення користувача щодо кроку (повторний запит замінює попереднє).

    Ключі й допустимі статуси: import — skipped; debts — declared_none;
    capacity — seen, dismissed; categorize — skipped; assets — skipped.
    until (YYYY-MM-DD) — лише для dismissed: до якої дати крок прихований; без
    нього — сьогодні + 7 днів. Повертає 422 — невідомий ключ, недопустимий
    статус для кроку, until не для dismissed або until не пізніше сьогодні.
    """
    allowed = ALLOWED_STATUSES.get(step_key)
    if allowed is None:
        raise HTTPException(status_code=422, detail=f"Невідомий крок: {step_key}.")
    if request.status not in allowed:
        raise HTTPException(status_code=422, detail=f"Статус {request.status} недоступний для кроку {step_key}.")
    until = None
    if request.status == "dismissed":
        until = request.until or today + timedelta(days=DEFAULT_DISMISS_DAYS)
        if until <= today:
            raise HTTPException(status_code=422, detail="Дата «до» має бути пізнішою за сьогодні.")
    elif request.until is not None:
        raise HTTPException(status_code=422, detail="Дата «до» задається лише для «Не зараз».")

    values = {"user_id": current_user.id, "step_key": step_key, "status": request.status, "dismissed_until": until}
    stmt = insert(UserStepState).values(**values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[UserStepState.user_id, UserStepState.step_key],
        set_={"status": stmt.excluded.status, "dismissed_until": stmt.excluded.dismissed_until,
              "updated_at": func.clock_timestamp()},
    ).returning(UserStepState.updated_at)
    updated_at = (await db.execute(stmt)).scalar_one()
    await db.commit()
    return {"step_key": step_key, "status": request.status, "dismissed_until": until,
            "updated_at": updated_at.isoformat()}


@router.get("/quick-answers/{key}")
async def quick_answer(key: str, current_user: User = Depends(get_current_user)):
    """Повертає статичну відповідь на фіксоване питання ({key, label, markdown}); 404 — невідомий ключ."""
    if key not in QUICK_ANSWERS:
        raise HTTPException(status_code=404, detail="Такого питання немає.")
    label, markdown = QUICK_ANSWERS[key]
    return {"key": key, "label": label, "markdown": markdown}
