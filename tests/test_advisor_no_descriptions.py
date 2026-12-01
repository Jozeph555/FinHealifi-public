"""
Опис транзакції не потрапляє в текст контексту радника.

Користувач з боргами, прийнятим планом і транзакціями за кілька місяців
(дохід, витрати з категорією, без категорії, платежі за боргами); у кожної
транзакції опис містить унікальний вигаданий рядок. Текст
_format_context(build_advisor_context(...)) для кількох запитань не містить
ні цього рядка, ні його частин. «Сьогодні» — підміна
app.services.debt_ledger.today_kyiv; Claude API не викликається.
"""
import uuid
from datetime import date, datetime, timezone

import pytest

import app.services.debt_ledger as ledger
from app.api.debt import DebtCreateRequest, ExtraPaymentRequest, create_debt, optimize_with_extra
from app.api.transactions import ManualTransactionRequest, create_manual_transaction
from app.services import debt_plan_versions as versions_service
from app.services.advisor_context import build_advisor_context
from app.services.llm_advisor import _format_context

_REAL_TODAY = ledger.today_kyiv

QUESTIONS = (
    None,
    "Куди йдуть мої гроші?",
    "На що я найбільше витрачаю?",
    "Чи я виконую план?",
    "Скільки я переплачу відсотків?",
    "А якби я платив ще 2 000 грн?",
)


@pytest.fixture
def clock(monkeypatch):
    """Керований «сьогодні» для журналу, план-факту й радника."""
    state = {"today": date(2026, 11, 14)}
    monkeypatch.setattr(ledger, "today_kyiv",
                        lambda today=None: _REAL_TODAY(today) if today is not None else state["today"])
    return state


async def _transactions(db_session, user, marker: str) -> None:
    rows = []
    for month in (7, 8, 9, 10, 11):
        rows += [
            (datetime(2026, month, 5, 10, tzinfo=timezone.utc), f"Зарплата {marker}", 30_000, "Заробітна плата"),
            (datetime(2026, month, 8, 18, tzinfo=timezone.utc), f"Супермаркет {marker}", -6_000, "Продукти"),
            (datetime(2026, month, 12, 9, tzinfo=timezone.utc), f"Оренда {marker}", -9_000, "Житло та комунальні"),
            (datetime(2026, month, 15, 20, tzinfo=timezone.utc), f"Переказ {marker}", -700, None),
            (datetime(2026, month, 20, 10, tzinfo=timezone.utc), f"Платіж за кредит {marker}", -900,
             "Борги та кредити"),
        ]
    for when, description, amount, category in rows:
        await create_manual_transaction(
            ManualTransactionRequest(date=when, description=description, amount=amount, category=category),
            current_user=user, db=db_session,
        )


async def test_transaction_description_not_in_advisor_context(db_session, real_user, clock):
    marker = f"ВигаданийКонтрагент{uuid.uuid4().hex[:10]}"
    await _transactions(db_session, real_user, marker)
    today = clock["today"]
    await create_debt(DebtCreateRequest(name="Картка", balance=10000.0, monthly_rate=0.04, debt_type="revolving"),
                      current_user=real_user, db=db_session, today=today)
    await create_debt(DebtCreateRequest(name="Розстрочка", balance=6000.0, monthly_rate=0.02,
                                        debt_type="installment", min_payment=500.0),
                      current_user=real_user, db=db_session, today=today)
    draft = await optimize_with_extra(ExtraPaymentRequest(extra_monthly_uah=1000.0), current_user=real_user,
                                      db=db_session, months=36, today=today)
    _, created = await versions_service.accept_plan(db_session, real_user.id, draft["plan_id"], today)
    assert created

    texts = []
    for question in QUESTIONS:
        context = await build_advisor_context(real_user.id, session=db_session, question=question)
        text = _format_context(context)
        assert context["sentences"], question
        assert marker not in text, question
        assert marker[:12] not in text, question
        for word in ("Супермаркет", "Оренда", "Переказ"):
            assert word not in text, (question, word)
        texts.append(text)
    # Контекст справді побудовано з цих транзакцій: є речення про вільні гроші з історії.
    assert any("вільних грошей" in t for t in texts)
