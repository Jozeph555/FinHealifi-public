"""
HTTP-тести головного екрана (GET /home, POST /steps/{key}, GET /quick-answers/{key}) проти app.main.

Тимчасові користувачі реєструються через /auth/register; запити йдуть
справжніми маршрутами з JWT і справжньою get_db (дані комітяться в тестову
БД і видаляються після тесту). «Сьогодні» задається підміною
app.api.deps.today_kyiv. Сценарії: новий користувач; прийнятий план з
несплаченим місяцем; неузгоджений закритий місяць; відкладена версія плану
(щомісячні правила — за чинною версією); білий список кроків і
статусів; upsert з оновленням updated_at; ізоляція користувачів; збій
окремого блоку не дає 500; GET /home нічого не записує; статичні відповіді;
ознака has_plan (чернетка або прийнятий план).
"""
import uuid
from datetime import date, datetime, timezone

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select

import app.api.deps as deps
import app.services.home_context as home_context
from app.main import app as fastapi_app
from app.models.account import Account
from app.models.asset import Asset
from app.models.database import AsyncSessionLocal
from app.models.debt import Debt
from app.models.debt_plan import (
    DebtBalanceCheck, DebtPayment, DebtPlanMonth, DebtPlanSchedule, DebtPlanVersion,
)
from app.models.milp_plan import MilpPlan
from app.models.transaction import Transaction
from app.models.user import User
from app.models.user_step_state import UserStepState

DEBT = {"name": "Кредитка А", "balance": 12_345, "monthly_rate": 0.03, "min_payment": 600,
        "debt_type": "installment"}


@pytest_asyncio.fixture
async def clock(monkeypatch):
    """Керований «сьогодні»: підміняє app.api.deps.today_kyiv."""
    state = {"today": date(2026, 11, 14)}
    monkeypatch.setattr(deps, "today_kyiv", lambda today=None: state["today"])
    return state


async def _cleanup(user_id: str) -> None:
    async with AsyncSessionLocal() as s:
        version_ids = select(DebtPlanVersion.id).where(DebtPlanVersion.user_id == user_id)
        await s.execute(delete(DebtPlanSchedule).where(DebtPlanSchedule.version_id.in_(version_ids)))
        for model in (UserStepState, DebtPlanVersion, DebtPayment, DebtBalanceCheck, DebtPlanMonth, MilpPlan,
                      Debt, Transaction, Account, Asset):
            await s.execute(delete(model).where(model.user_id == user_id))
        await s.execute(delete(User).where(User.id == user_id))
        await s.commit()


async def _register(c: httpx.AsyncClient) -> str:
    email = f"home-{uuid.uuid4().hex[:12]}@example.com"
    password = "test-password-123"
    assert (await c.post("/auth/register", json={"email": email, "password": password})).status_code == 201
    resp = await c.post("/auth/login", json={"email": email, "password": password})
    c.headers["Authorization"] = f"Bearer {resp.json()['access_token']}"
    return (await c.get("/auth/me")).json()["id"]


@pytest_asyncio.fixture
async def make_client(clock):
    """Фабрика клієнтів, кожен — окремий зареєстрований користувач; дані видаляються після тесту."""
    clients, users = [], []

    async def _make():
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=fastapi_app), base_url="http://test")
        clients.append(c)
        user_id = await _register(c)
        users.append(user_id)
        c.user_id = user_id
        return c

    try:
        yield _make
    finally:
        for c in clients:
            await c.aclose()
        for user_id in users:
            await _cleanup(user_id)


@pytest_asyncio.fixture
async def api(make_client):
    """Клієнт одного тимчасового користувача."""
    return await make_client()


async def _home(c) -> dict:
    resp = await c.get("/home")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _keys(body) -> list[str]:
    return [a["key"] for a in body["actions"]]


async def _accepted_plan(c, extra=1_000) -> dict:
    assert (await c.post("/debt", json=DEBT)).status_code == 201
    draft = await c.post("/debt/optimize", json={"extra_monthly_uah": extra})
    assert draft.status_code == 201, draft.text
    resp = await c.post(f"/debt/plans/{draft.json()['plan_id']}/accept")
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _add_transactions(user_id: str, n: int, *, pending: int = 0) -> None:
    async with AsyncSessionLocal() as s:
        account = Account(id=f"test-acc-{uuid.uuid4()}", user_id=user_id, source_type="manual")
        s.add(account)
        await s.flush()
        ts = int(datetime(2026, 10, 10, 12, tzinfo=timezone.utc).timestamp())
        for i in range(n):
            s.add(Transaction(
                id=str(uuid.uuid4()), user_id=user_id, account_id=account.id, time=ts + i, time_precision="date",
                description="Опис", amount=-10_000, amount_uah=-100,
                category="pending" if i < pending else "Продукти", category_method="manual",
            ))
        await s.commit()


async def _step_rows(user_id: str) -> dict:
    async with AsyncSessionLocal() as s:
        rows = (await s.execute(select(UserStepState).where(UserStepState.user_id == user_id))).scalars().all()
    return {r.step_key: (r.status, r.dismissed_until, r.updated_at) for r in rows}


# --- GET /home ---------------------------------------------------------------------------------

async def test_new_user_home(api):
    body = await _home(api)
    assert body["summary"] is None
    assert _keys(body)[0] == "import"
    assert "debts" in _keys(body)
    onboarding = body["onboarding"]
    assert onboarding is not None
    assert onboarding["total"] == len(onboarding["steps"])
    assert {s["key"] for s in onboarding["steps"]} == {"import", "debts", "capacity", "plan", "assets"}
    assert (onboarding["done"], onboarding["total"]) == (0, 5)
    assert {q["key"] for q in body["quick_questions"]} >= {"about", "where_to_start", "how_plan_works",
                                                           "what_is_capacity"}
    first = body["actions"][0]
    assert first["secondary"] == {"label": "Додам вручну", "status": "skipped"}
    assert set(first) >= {"key", "kind", "title", "reason", "route", "priority", "required", "severity"}


async def test_accepted_plan_unpaid_month_gives_pay_due(api):
    await _accepted_plan(api)
    body = await _home(api)
    assert body["onboarding"] is None
    assert body["actions"][0]["key"] == "pay_due"
    assert body["actions"][0]["route"] == "/debts"
    assert body["actions"][0]["title"].endswith("— Кредитка А")
    summary = body["summary"]
    assert summary["total_debt"] == pytest.approx(12_345)
    assert summary["due_this_month"] > 0
    assert summary["paid_this_month"] == 0
    assert summary["payoff_date"] is not None


async def test_unresolved_closed_month_gives_enter_payments(api, clock):
    clock["today"] = date(2026, 10, 14)
    await _accepted_plan(api)
    clock["today"] = date(2026, 11, 14)
    body = await _home(api)
    action = next(a for a in body["actions"] if a["key"] == "enter_payments")
    assert action["title"] == "Внеси платежі за жовтень 2026 р."
    assert action["route"] == "/debts"
    assert action["secondary"] is None
    assert "behind_plan" not in _keys(body)


async def test_summary_without_plan(api):
    assert (await api.post("/debt", json=DEBT)).status_code == 201
    body = await _home(api)
    assert (body["onboarding"]["done"], body["onboarding"]["total"]) == (1, 5)
    assert body["summary"] == {"total_debt": pytest.approx(12_345), "due_this_month": None,
                               "paid_this_month": None, "payoff_date": None}
    assert "plan" in _keys(body)


async def test_has_plan_flag(api):
    assert (await _home(api))["has_plan"] is False
    assert (await api.post("/debt", json=DEBT)).status_code == 201
    assert (await _home(api))["has_plan"] is False
    draft = await api.post("/debt/optimize", json={"extra_monthly_uah": 1_000})
    assert draft.status_code == 201, draft.text
    assert (await _home(api))["has_plan"] is True
    assert (await api.post(f"/debt/plans/{draft.json()['plan_id']}/accept")).status_code == 201
    assert (await _home(api))["has_plan"] is True


async def test_home_does_not_write(api):
    await _accepted_plan(api)
    await _add_transactions(api.user_id, 5, pending=2)

    async def _counts():
        async with AsyncSessionLocal() as s:
            return [
                (await s.execute(select(func.count()).select_from(m).where(m.user_id == api.user_id))).scalar_one()
                for m in (UserStepState, MilpPlan, DebtPlanVersion, DebtPayment, DebtBalanceCheck, DebtPlanMonth,
                          Transaction)
            ]

    before = await _counts()
    await _home(api)
    await _home(api)
    assert await _counts() == before


@pytest.mark.parametrize("target", ["plan_fact", "plan_outcome", "historical_free_cash_flow", "active_debt_states"])
async def test_failing_block_does_not_break_home(api, monkeypatch, target):
    await _accepted_plan(api)
    await _add_transactions(api.user_id, 3)

    async def _boom(*args, **kwargs):
        raise RuntimeError("збій блоку")

    module = {"plan_fact": home_context.versions_service, "plan_outcome": home_context.debt_outcome,
              "historical_free_cash_flow": home_context.affordability,
              "active_debt_states": home_context.ledger}[target]
    monkeypatch.setattr(module, target, _boom)

    body = await _home(api)
    assert isinstance(body["actions"], list)
    assert body["summary"] is not None
    if target == "plan_fact":
        assert "pay_due" not in _keys(body)
        assert body["summary"]["due_this_month"] is None
    else:
        assert "pay_due" in _keys(body)
    if target == "active_debt_states":
        assert body["summary"]["total_debt"] is None


# --- POST /steps -------------------------------------------------------------------------------

async def test_step_whitelist_and_statuses(api):
    assert (await api.post("/steps/plan", json={"status": "skipped"})).status_code == 422
    assert (await api.post("/steps/unknown", json={"status": "skipped"})).status_code == 422
    assert (await api.post("/steps/import", json={"status": "bogus"})).status_code == 422
    assert (await api.post("/steps/import", json={"status": "declared_none"})).status_code == 422
    assert (await api.post("/steps/categorize", json={"status": "dismissed"})).status_code == 422
    assert (await api.post("/steps/debts", json={"status": "skipped"})).status_code == 422
    assert (await api.post("/steps/capacity", json={"status": "dismissed", "until": "2026-11-14"})).status_code == 422
    assert (await api.post("/steps/import", json={"status": "skipped", "until": "2026-12-01"})).status_code == 422
    assert await _step_rows(api.user_id) == {}


async def test_step_upsert_updates_status_and_timestamp(api):
    resp = await api.post("/steps/capacity", json={"status": "dismissed"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["dismissed_until"] == "2026-11-21"
    first = (await _step_rows(api.user_id))["capacity"]

    resp = await api.post("/steps/capacity", json={"status": "seen"})
    assert resp.status_code == 200, resp.text
    second = (await _step_rows(api.user_id))["capacity"]
    assert second[0] == "seen" and second[1] is None
    assert second[2] > first[2]


async def test_steps_affect_home(api):
    assert (await api.post("/steps/import", json={"status": "skipped"})).status_code == 200
    assert (await api.post("/steps/debts", json={"status": "declared_none"})).status_code == 200
    body = await _home(api)
    assert "import" not in _keys(body) and "debts" not in _keys(body)
    assert body["onboarding"] is None


async def test_users_are_isolated(make_client):
    a = await make_client()
    b = await make_client()
    assert (await b.post("/steps/import", json={"status": "skipped"})).status_code == 200
    assert (await b.post("/steps/assets", json={"status": "skipped"})).status_code == 200
    b_before = await _step_rows(b.user_id)

    body_a = await _home(a)
    assert "import" in _keys(body_a) and "assets" in _keys(body_a)

    assert (await a.post("/steps/import", json={"status": "skipped"})).status_code == 200
    assert await _step_rows(b.user_id) == b_before
    assert set(await _step_rows(a.user_id)) == {"import"}
    assert "assets" not in _keys(await _home(b))


# --- статичні відповіді ------------------------------------------------------------------------

async def test_quick_answers(api):
    resp = await api.get("/quick-answers/how_plan_works")
    assert resp.status_code == 200
    body = resp.json()
    assert "не гарантія" in body["markdown"]
    assert "борг з найвищою ставкою" in body["markdown"]
    assert not any(ch.isdigit() for ch in body["markdown"].replace("1.", "").replace("2.", "").replace("3.", ""))
    assert (await api.get("/quick-answers/nope")).status_code == 404


async def test_quick_answer_why_extra_goes_there(api):
    keys = [q["key"] for q in (await _home(api))["quick_questions"]]
    assert keys.index("why_extra_goes_there") == keys.index("how_plan_works") + 1
    labels = {q["key"]: q["label"] for q in (await _home(api))["quick_questions"]}
    assert labels["why_extra_goes_there"] == "Чому додаткові гроші йдуть на цей борг?"
    resp = await api.get("/quick-answers/why_extra_goes_there")
    assert resp.status_code == 200
    body = resp.json()
    assert body["label"] == "Чому додаткові гроші йдуть на цей борг?"
    assert "найбільше зменшує загальну переплату" in body["markdown"]
    assert "«План погашення»" in body["markdown"]
    assert "«Порівняння всіх стратегій»" in body["markdown"]
    assert not any(ch.isdigit() for ch in body["markdown"])


async def test_deferred_version_monthly_rules_use_version_in_force(api, clock, monkeypatch):
    # v1 прийнято в жовтні (чинна з жовтня); v2 прийнято в листопаді й почне діяти з грудня.
    clock["today"] = date(2026, 10, 14)
    v1 = await _accepted_plan(api, extra=1_000)
    clock["today"] = date(2026, 11, 14)
    draft = await api.post("/debt/optimize", json={"extra_monthly_uah": 3_000})
    assert draft.status_code == 201, draft.text
    v2 = await api.post(f"/debt/plans/{draft.json()['plan_id']}/accept")
    assert v2.status_code == 201, v2.text
    assert v2.json()["effective_from"] == "2026-12-01"
    assert v2.json()["materialized"] is False
    await _add_transactions(api.user_id, 3)

    seen_extra = []
    real_history = home_context.affordability.historical_free_cash_flow

    async def _spy(session, user_id, extra, *args, **kwargs):
        seen_extra.append(extra)
        return await real_history(session, user_id, extra, *args, **kwargs)

    monkeypatch.setattr(home_context.affordability, "historical_free_cash_flow", _spy)

    body = await _home(api)
    nov_v1 = next(m for m in v1["schedule"] if m["month"] == "2026-11")
    assert body["summary"]["due_this_month"] == pytest.approx(nov_v1["total_payment"])
    pay_due = next(a for a in body["actions"] if a["key"] == "pay_due")
    assert pay_due["title"] == f"Сплати {round(nov_v1['debts'][0]['payment']):,} грн — Кредитка А".replace(",", " ")
    assert body["summary"]["payoff_date"] == v1["payoff_month"]
    assert "enter_payments" in _keys(body)
    assert seen_extra == [pytest.approx(1_000)]
