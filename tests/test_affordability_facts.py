"""
Тести поля facts_sentence у GET /debt/affordability і того, що калькулятор не змінює план.

facts_sentence — речення з фактами (місяці з від'ємним вільним потоком);
null, якщо повних місяців менше 3 або дані застарілі (прямий запит без даних
— 200). Запити з різними extra не створюють чернеток, не змінюють
extra_monthly_uah останньої чернетки й прийняту версію плану.

HTTP — через httpx ASGITransport на мінімальному FastAPI з роутерами боргів і план-факту.
"""
import httpx
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import func, select

import app.api.debt as debt_module
import app.api.debt_plan_fact as plan_fact_module
from app.api.deps import get_current_user, get_db
from app.models.debt_plan import DebtPlanVersion
from app.models.milp_plan import MilpPlan
from tests.test_affordability import _seed_months


@pytest_asyncio.fixture
async def client(db_session, real_user):
    app = FastAPI()
    app.include_router(debt_module.router)
    app.include_router(plan_fact_module.router)

    async def _db():
        yield db_session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: real_user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_facts_sentence_counts_negative_months(db_session, real_user, client):
    # k = 1..13; k=13 вікно відкидає як неповний, лишається 12 місяців. Мінус у k = 1..4.
    await _seed_months(db_session, real_user, range(1, 14), income_of=lambda k: 40_000,
                       expense_of=lambda k: 45_000 if k <= 4 else 30_000)
    body = (await client.get("/debt/affordability", params={"extra": 1_000})).json()
    assert body["n_months_used"] == 12
    assert body["facts_sentence"] == "У 4 з 12 місяців після обов'язкових платежів лишався мінус."


async def test_facts_sentence_without_negative_months(db_session, real_user, client):
    await _seed_months(db_session, real_user, range(1, 6), income_of=lambda k: 40_000, expense_of=lambda k: 30_000)
    body = (await client.get("/debt/affordability", params={"extra": 0, "months": 3})).json()
    assert body["facts_sentence"] == "У жодному з 3 місяців після обов'язкових платежів не було мінусу."


async def test_facts_sentence_null_without_data(client):
    resp = await client.get("/debt/affordability", params={"extra": 1_500})
    assert resp.status_code == 200
    body = resp.json()
    assert body["n_months_used"] == 0
    assert body["facts_sentence"] is None


async def test_facts_sentence_null_with_short_history(db_session, real_user, client):
    await _seed_months(db_session, real_user, range(1, 3), income_of=lambda k: 40_000, expense_of=lambda k: 30_000)
    body = (await client.get("/debt/affordability", params={"extra": 0})).json()
    assert body["n_months_used"] < 3
    assert body["facts_sentence"] is None


def test_facts_sentence_null_when_stale():
    result = {"n_months_used": 12, "data_stale": True, "months": [{"month": "x", "fcf_uah": -1.0}] * 12}
    assert debt_module.affordability_facts_sentence(result) is None


def test_facts_sentence_month_forms():
    rows = [{"month": "x", "fcf_uah": -1.0}] * 21
    assert debt_module.affordability_facts_sentence({"n_months_used": 21, "data_stale": False, "months": rows}) \
        == "У 21 з 21 місяця після обов'язкових платежів лишався мінус."


async def test_affordability_does_not_change_plan(db_session, real_user, client):
    await _seed_months(db_session, real_user, range(1, 8), income_of=lambda k: 40_000, expense_of=lambda k: 30_000)
    resp = await client.post("/debt", json={"name": "Кредитка А", "balance": 12_345, "monthly_rate": 0.03,
                                            "min_payment": 600, "debt_type": "installment"})
    assert resp.status_code == 201, resp.text
    draft = (await client.post("/debt/optimize", json={"extra_monthly_uah": 1_000})).json()
    accepted = await client.post(f"/debt/plans/{draft['plan_id']}/accept")
    assert accepted.status_code == 201, accepted.text

    async def _state():
        plans = (await db_session.execute(select(func.count()).select_from(MilpPlan)
                                          .where(MilpPlan.user_id == real_user.id))).scalar_one()
        latest = (await client.get("/debt/plan/latest")).json()
        versions = (await db_session.execute(select(DebtPlanVersion.id, DebtPlanVersion.status,
                                                    DebtPlanVersion.extra_monthly_kop)
                                             .where(DebtPlanVersion.user_id == real_user.id))).all()
        return plans, latest["plan_id"], latest["extra_monthly_uah"], sorted(versions)

    before = await _state()
    for extra in (0, 500, 2_500, 9_999):
        assert (await client.get("/debt/affordability", params={"extra": extra})).status_code == 200
    assert await _state() == before
    assert before[2] == 1_000
