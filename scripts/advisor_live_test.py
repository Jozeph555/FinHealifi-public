"""
Живий тест AI-радника: реальний POST /advisor/answer (модель з CLAUDE_MODEL) на
вигаданих сценаріях A/B/C в окремій БД finhealifi_advisor_test.

Сценарії (борги генеруються random.Random(SEED), однакові для всіх сценаріїв):
- A: прийнятий план, усі закриті місяці сплачено за планом;
- B: перший план сплачено в першому місяці, наступний місяць закрито позначкою
  «платежів не було», нова версія плану від фактичних залишків з першого числа
  місяця прогону;
- C: борги внесено, плану й чернетки немає.
Прогін питань — при APP_TODAY_OVERRIDE = RUN_DATE.

Запити йдуть у застосунок у тому самому процесі (httpx.ASGITransport): справжні
маршрути, JWT і виклики Claude; lifespan із планувальником не запускається.
Контекст радника й спрацювання вбудованої перевірки беруться з логера
app.services.llm_advisor (ADVISOR_LOG_CONTEXT=1 лише на час прогону, у процесі
скрипта). Перевірка чисел К1/К2 — scripts/advisor_numbers.py.

Відтворення з нуля (з кореня репозиторію):
    docker-compose up -d db_test
    docker-compose exec db_test createdb -U finhealifi_user finhealifi_advisor_test
    DATABASE_URL=postgresql://finhealifi_user:finhealifi_pass@localhost:5434/finhealifi_advisor_test alembic upgrade head
    python -m scripts.advisor_live_test --reset --label <мітка>   # лише сценарії, без моделі
    python -m scripts.advisor_live_test --yes --label <мітка>     # сценарії + прогін питань

URL БД — ADVISOR_TEST_DATABASE_URL (оточення або .env), інакше DEFAULT_DB_URL.
Дозволена лише БД ALLOWED_DB_NAME; dev-БД (порт DEV_DB_PORT) і finhealifi_test
відхиляються. Ключ Anthropic береться лише з .env.

Вивід у results/advisor_run_<label>/: advisor_test.csv, advisor_test_rating.csv, advisor_test_raw.jsonl,
advisor_test_summary.md, advisor_test_failures.md, advisor_test_state_{A,B,C}.json,
advisor_test_scenarios.json.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import io
import json
import logging
import math
import os
import random
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from scripts import advisor_numbers as nums

REPO_ROOT = Path(__file__).resolve().parents[1]
RESULTS = REPO_ROOT / "results"
QUESTIONS_FILE = REPO_ROOT / "scripts" / "data" / "advisor_questions.json"

ALLOWED_DB_NAME = "finhealifi_advisor_test"
FORBIDDEN_DB_NAMES = {"finhealifi_test", "finhealifi"}
DEV_DB_PORT = 5436
DEFAULT_DB_URL = f"postgresql://finhealifi_user:finhealifi_pass@localhost:5434/{ALLOWED_DB_NAME}"

SEED = 20261109
EXTRA_UAH = 1500
PASSWORD = "advisor-live-test-pass"
EMAILS = {s: f"advisor-live-{s.lower()}@example.com" for s in ("A", "B", "C")}
RUN_DATE = date(2026, 12, 2)
REPEATS = 3

LOGGER_NAMES = ("app.services.llm_advisor", "app.services.advisor_context")
RETRY_PREFIX = "радник (answer): відповідь порушила правила"
FALLBACK_PREFIX = "радник (answer): повторна відповідь теж порушила"
CONTEXT_PREFIX = "ADVISOR_LOG_CONTEXT"

# Блоки контексту радника і ендпойнти-джерела К2.
CONTEXT_BLOCKS = [
    ("1", "Службові речення («План застарів або відсутній…» тощо)", "C", "GET /debt", "чисел немає; у C К2 звіряє з GET /debt"),
    ("2", "Бюджет «Щомісяця на борги йде X: Y обов'язкових і Z понад них»", "A, B",
     "GET /debt/plan/active (effective.total_monthly_payment, min_payments_total, extra_monthly)", ""),
    ("3", "Рядок боргу «залишилось X, цього місяця платити Y»", "A, B",
     "GET /debt (balance); GET /debt/plan/active (schedule[].debts[].payment)", "ставки й мін. платежі — у GET /debt"),
    ("4", "Фокус-борг «X грн понад обов'язковий платіж»", "A, B", "—", "похідне, ендпойнта немає"),
    ("5", "Закриття «усі борги закриються <місяць рік> (через N міс.), переплата X»", "A, B",
     "GET /debt/plan/active (payoff_month, months_to_payoff, total_interest)", "N — похідне"),
    ("6", "Наслідок внесених платежів", "A, B", "GET /debt/plan-fact/outcome", "поле sentence не використовується"),
    ("7", "Статус закритих місяців і «Разом за закриті місяці»", "A, B", "GET /debt/plan-fact",
     "суми «Разом» — похідні"),
    ("8", "Попередній план і різниця з чинним", "B",
     "POST /debt/plans/{id}/accept (тіло v1, збережене під час побудови); GET /debt/plan/active (v2)",
     "зсув і різниця — похідні"),
    ("9", "«Разом боргів зараз X»", "A, B", "GET /debt", "похідне (сума залишків)"),
    ("10", "Порівняння стратегій", "A", "GET /debt/plan/active (comparison); GET /debt/plan/latest", "різниці — похідні"),
    ("11", "Доступність «У k з n останніх місяців…»", "—", "GET /debt/affordability", "транзакцій немає"),
    ("12", "Заощадження, сценарій заощаджень, арбітраж", "—", "GET /assets", "активів немає"),
    ("13", "Сценарій «якби додати Z»", "B (питання 10, 15)",
     "POST /debt/optimize-raw (без збереження; бюджет = total_monthly_payment і + Z)", "різниці — похідні"),
    ("14", "Резерв, «Це лише сценарій…»", "B", "—", "чисел немає"),
]


class SetupError(RuntimeError):
    """Крок побудови сценарію повернув неочікуваний статус."""
    pass


class GuardRefused(RuntimeError):
    """Ціль БД або джерело ключа не пройшли перевірку."""
    pass


# --- оточення ---------------------------------------------------------------------------------

@dataclass
class EnvPlan:
    """Значення оточення до запуску й підготовлені для прогону."""
    db_url: str
    db_target: str
    key_last4: str
    key_source: str
    original: dict[str, str | None]


SAVED_ENV_KEYS = ("ADVISOR_LOG_CONTEXT", "APP_TODAY_OVERRIDE", "DATABASE_URL", "ANTHROPIC_API_KEY")


def check_db_url(url: str, dotenv: dict) -> str:
    """Перевіряє URL БД для тесту й повертає «хост:порт/база».

    Raises:
        GuardRefused: немає порту; порт dev-БД; заборонене ім'я БД; ім'я не
            ALLOWED_DB_NAME; URL збігається з DATABASE_URL чи TEST_DATABASE_URL.
    """
    parsed = make_url(url)
    target = f"{parsed.host}:{parsed.port}/{parsed.database}"
    if parsed.port is None:
        raise GuardRefused(f"у URL тестової БД немає явного порту ({target})")
    if parsed.port == DEV_DB_PORT:
        raise GuardRefused(f"{target}: порт {DEV_DB_PORT} — dev-БД; живий тест радника на ній не запускається")
    if parsed.database in FORBIDDEN_DB_NAMES:
        raise GuardRefused(f"{target}: БД {parsed.database} заборонена для живого тесту (лише {ALLOWED_DB_NAME})")
    if parsed.database != ALLOWED_DB_NAME:
        raise GuardRefused(f"{target}: дозволена лише БД {ALLOWED_DB_NAME}")
    for name in ("DATABASE_URL", "TEST_DATABASE_URL"):
        for other in {os.environ.get(name), dotenv.get(name)} - {None}:
            if make_url(other).render_as_string(hide_password=False) == parsed.render_as_string(hide_password=False):
                raise GuardRefused(f"{target}: URL збігається з {name}")
    return target


def prepare_environment() -> EnvPlan:
    """Перевіряє ціль БД і ключ, готує оточення до імпорту app.

    Ключ ANTHROPIC_API_KEY береться з .env; якщо в оточенні shell є інший
    ключ — відмова. DATABASE_URL у процесі замінюється на URL тестової БД.

    Raises:
        GuardRefused: див. check_db_url; ключа немає в .env або він відрізняється від ключа в оточенні.
    """
    dotenv = dotenv_values(REPO_ROOT / ".env")
    original = {k: os.environ.get(k) for k in SAVED_ENV_KEYS}
    url = os.environ.get("ADVISOR_TEST_DATABASE_URL") or dotenv.get("ADVISOR_TEST_DATABASE_URL") or DEFAULT_DB_URL
    target = check_db_url(url, dotenv)

    key = dotenv.get("ANTHROPIC_API_KEY")
    if not key:
        raise GuardRefused("ANTHROPIC_API_KEY немає в .env")
    shell_key = os.environ.get("ANTHROPIC_API_KEY")
    if shell_key and shell_key != key:
        raise GuardRefused("ANTHROPIC_API_KEY в оточенні shell відрізняється від .env; зніми його (unset) і повтори")
    os.environ["ANTHROPIC_API_KEY"] = key
    os.environ["DATABASE_URL"] = url
    os.environ.pop("APP_TODAY_OVERRIDE", None)
    return EnvPlan(url, target, key[-4:], f"{REPO_ROOT / '.env'}", original)


def set_today(d: date) -> None:
    """Задає «сьогодні» застосунку через APP_TODAY_OVERRIDE."""
    os.environ["APP_TODAY_OVERRIDE"] = d.isoformat()


async def check_live_db(engine) -> None:
    """Перевіряє на живому з'єднанні ім'я БД і версію схеми Alembic.

    Raises:
        GuardRefused: інша БД, немає alembic_version або версія не head.
    """
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import text

    async with engine.connect() as conn:
        name = (await conn.execute(text("SELECT current_database()"))).scalar_one()
        if name != ALLOWED_DB_NAME:
            raise GuardRefused(f"живе з'єднання веде до БД {name}, очікується {ALLOWED_DB_NAME}")
        try:
            versions = {r[0] for r in (await conn.execute(text("SELECT version_num FROM alembic_version")))}
        except Exception as exc:
            raise GuardRefused("у БД немає alembic_version: виконай alembic upgrade head (див. шапку скрипта)") from exc
    heads = set(ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini"))).get_heads())
    if versions != heads:
        raise GuardRefused(f"схема БД {sorted(versions)} не на head {sorted(heads)}: виконай alembic upgrade head")


# --- скидання ---------------------------------------------------------------------------------

def _owned_tables(metadata):
    """Повертає таблиці з умовою «рядок належить користувачам ids» (функція від ids), діти перед батьками."""
    from sqlalchemy import select

    users = metadata.tables["users"]
    conds = {}

    def cond_for(table):
        if table.name in conds:
            return conds[table.name]
        if table is users:
            conds[table.name] = lambda ids: users.c.id.in_(ids)
            return conds[table.name]
        parts = []
        if "user_id" in table.c:
            parts.append(lambda ids, t=table: t.c.user_id.in_(ids))
        for fk in table.foreign_keys:
            parent = fk.column.table
            if parent is table:
                continue
            if parent is users:
                parts.append(lambda ids, col=fk.parent: col.in_(ids))
                continue
            parent_cond = cond_for(parent)
            if parent_cond is not None:
                parts.append(lambda ids, col=fk.parent, pc=fk.column, pcond=parent_cond:
                             col.in_(select(pc).where(pcond(ids))))
        if not parts:
            conds[table.name] = None
            return None
        from sqlalchemy import or_
        conds[table.name] = lambda ids, ps=parts: or_(*[p(ids) for p in ps])
        return conds[table.name]

    out = []
    for table in reversed(metadata.sorted_tables):
        cond = cond_for(table)
        if cond is not None:
            out.append((table, cond))
    return out


async def reset_users(engine) -> list[tuple[str, int, int]]:
    """Видаляє всі рядки тестових користувачів EMAILS з усіх таблиць в одній транзакції.

    Спершу збирає первинні ключі рядків до видалення, потім видаляє (діти
    перед батьками), потім контрольно рахує рядки з тими самими ключами та за
    тими самими умовами. Ненульовий контроль — помилка й відкат.

    Returns:
        Список (таблиця, видалено, контроль після видалення).

    Raises:
        RuntimeError: контрольний підрахунок не нульовий.
    """
    from sqlalchemy import delete, func, select, tuple_

    from app.models.database import Base

    owned = _owned_tables(Base.metadata)
    users = Base.metadata.tables["users"]
    report = []
    async with engine.begin() as conn:
        ids = [r[0] for r in await conn.execute(select(users.c.id).where(users.c.email.in_(list(EMAILS.values()))))]
        if not ids:
            return [(t.name, 0, 0) for t, _ in owned]
        keys = {}
        for table, cond in owned:
            pk = list(table.primary_key.columns)
            keys[table.name] = [tuple(r) for r in await conn.execute(select(*pk).where(cond(ids)))]
        for table, cond in owned:
            if keys[table.name]:
                pk = list(table.primary_key.columns)
                await conn.execute(delete(table).where(tuple_(*pk).in_(keys[table.name])))
        for table, cond in owned:
            pk = list(table.primary_key.columns)
            left = 0
            if keys[table.name]:
                left += (await conn.execute(
                    select(func.count()).select_from(table).where(tuple_(*pk).in_(keys[table.name])))).scalar_one()
            left += (await conn.execute(select(func.count()).select_from(table).where(cond(ids)))).scalar_one()
            report.append((table.name, len(keys[table.name]), left))
        if any(left for _, _, left in report):
            raise RuntimeError(f"контрольний підрахунок після видалення не нульовий: {report}")
    return report


# --- HTTP ------------------------------------------------------------------------------------

class Api:
    """Клієнт застосунку в тому самому процесі (httpx.ASGITransport)."""

    def __init__(self, app):
        """Створює клієнт для FastAPI-застосунку app."""
        import httpx
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://advisor-live-test",
                                        timeout=300)

    async def call(self, method: str, path: str, token: str | None = None, expect=(200,), **kwargs):
        """Виконує запит; повертає (статус, JSON-тіло або текст).

        Raises:
            SetupError: статус не з expect.
        """
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        r = await self.client.request(method, path, headers=headers, **kwargs)
        try:
            body = r.json()
        except ValueError:
            body = r.text
        if expect and r.status_code not in expect:
            raise SetupError(f"{method} {path} → {r.status_code}: {body}")
        return r.status_code, body

    async def close(self) -> None:
        """Закриває клієнт."""
        await self.client.aclose()


# --- сценарії --------------------------------------------------------------------------------

def generate_debts(seed: int = SEED) -> list[dict]:
    """Генерує три вигадані борги детерміновано з seed."""
    rng = random.Random(seed)
    return [
        {"name": "Кредитна картка", "debt_type": "revolving",
         "balance": float(rng.randrange(30_000, 60_001, 100)),
         "monthly_rate": round(rng.uniform(0.030, 0.040), 4), "min_payment": None},
        {"name": "Споживчий кредит", "debt_type": "installment",
         "balance": float(rng.randrange(70_000, 110_001, 100)),
         "monthly_rate": round(rng.uniform(0.015, 0.025), 4),
         "min_payment": float(rng.randrange(3_000, 4_501, 50))},
        {"name": "Позика від МФО", "debt_type": "installment",
         "balance": float(rng.randrange(8_000, 15_001, 100)),
         "monthly_rate": round(rng.uniform(0.020, 0.030), 4),
         "min_payment": float(rng.randrange(700, 1_201, 50))},
    ]


async def _register(api: Api, scenario: str) -> str:
    """Реєструє користувача сценарію й повертає токен."""
    _, body = await api.call("POST", "/auth/register", expect=(201,),
                             json={"email": EMAILS[scenario], "password": PASSWORD})
    return body["access_token"]


async def _create_debts(api: Api, token: str, debts: list[dict]) -> None:
    """Створює борги користувача."""
    for d in debts:
        await api.call("POST", "/debt", token, expect=(201,), json=d)


async def _optimize_and_accept(api: Api, token: str) -> tuple[dict, dict]:
    """Будує чернетку з EXTRA_UAH і приймає її; повертає (чернетка, версія)."""
    _, draft = await api.call("POST", "/debt/optimize", token, expect=(201,), json={"extra_monthly_uah": EXTRA_UAH})
    _, version = await api.call("POST", f"/debt/plans/{draft['plan_id']}/accept", token, expect=(201,))
    return draft, version


async def _pay_month_by_plan(api: Api, token: str, month: date) -> list[dict]:
    """Вносить на 15-те число місяця month платежі за розкладом чинної версії; повертає внесене."""
    paid_on = month.replace(day=15)
    set_today(paid_on)
    _, active = await api.call("GET", "/debt/plan/active", token)
    effective = active.get("effective") or active
    key = month.strftime("%Y-%m")
    rows = next((m for m in effective["schedule"] if m["month"] == key), None)
    if rows is None:
        raise SetupError(f"у розкладі чинної версії немає місяця {key}")
    paid = []
    for d in rows["debts"]:
        if d["payment"] > 0:
            _, p = await api.call("POST", "/debt/payments", token, expect=(201,),
                                  json={"debt_id": d["debt_id"], "paid_on": paid_on.isoformat(), "amount": d["payment"]})
            paid.append(p)
    return paid


async def build_scenarios(api: Api, debts: list[dict]) -> dict:
    """Будує сценарії A, B, C; повертає токени й тіла відповідей кроків побудови."""
    out = {}

    # A: перший план з вересня, вересень–листопад сплачено за планом.
    set_today(date(2026, 9, 1))
    token = await _register(api, "A")
    await _create_debts(api, token, debts)
    draft, v1 = await _optimize_and_accept(api, token)
    payments = {}
    for month in (date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)):
        payments[month.strftime("%Y-%m")] = await _pay_month_by_plan(api, token, month)
    out["A"] = {"token": token, "steps": {"draft_v1": draft, "accept_v1": v1, "payments": payments}}

    # B: перший план з жовтня, жовтень сплачено, друга версія з грудня, листопад без платежів.
    set_today(date(2026, 10, 1))
    token = await _register(api, "B")
    await _create_debts(api, token, debts)
    draft1, v1 = await _optimize_and_accept(api, token)
    payments = {"2026-10": await _pay_month_by_plan(api, token, date(2026, 10, 1))}
    set_today(date(2026, 11, 20))
    draft2, v2 = await _optimize_and_accept(api, token)
    set_today(RUN_DATE)
    _, mark = await api.call("PUT", "/debt/plan-fact/months/2026-11/no-payments", token, json={"confirmed": True})
    _, materialized = await api.call("POST", "/debt/plan/materialize", token, expect=(201,), params={"force": "true"})
    out["B"] = {"token": token, "steps": {"draft_v1": draft1, "accept_v1": v1, "payments": payments,
                                          "draft_v2": draft2, "accept_v2": v2, "no_payments_mark": mark,
                                          "materialize_v2": materialized}}

    # C: лише борги.
    set_today(RUN_DATE)
    token = await _register(api, "C")
    await _create_debts(api, token, debts)
    out["C"] = {"token": token, "steps": {}}
    return out


async def snapshot_state(api: Api, scenario: str, token: str, steps: dict, questions: list[dict]) -> dict:
    """Знімає відповіді ендпойнтів-джерел К2 для сценарію при RUN_DATE."""
    set_today(RUN_DATE)
    endpoints = {}
    for name, path, params in (
        ("debts", "/debt", None),
        ("plan_active", "/debt/plan/active", None),
        ("plan_fact", "/debt/plan-fact", None),
        ("plan_fact_outcome", "/debt/plan-fact/outcome", None),
        ("plan_latest", "/debt/plan/latest", None),
        ("affordability", "/debt/affordability", {"extra": EXTRA_UAH}),
        ("assets", "/assets", None),
        ("today", "/debt/today", None),
    ):
        status, body = await api.call("GET", path, token, expect=None, params=params)
        endpoints[name] = {"method": "GET", "path": path, "params": params, "status": status, "body": body}

    what_if = {}
    active = endpoints["plan_active"]
    if active["status"] == 200:
        budget = (active["body"].get("effective") or active["body"])["total_monthly_payment"]
        debt_items = [{k: d[k] for k in ("name", "balance", "monthly_rate", "min_payment", "debt_type")}
                      for d in endpoints["debts"]["body"]]
        amounts = sorted({q["what_if_amount"] for q in questions if q.get("what_if_amount") and scenario in q["scenarios"]})
        for label, b in [("base", budget)] + [(f"plus_{int(a)}", budget + a) for a in amounts]:
            status, body = await api.call("POST", "/debt/optimize-raw", token, expect=None,
                                          json={"debts": debt_items, "monthly_budget": b, "months": 36})
            what_if[label] = {"method": "POST", "path": "/debt/optimize-raw", "monthly_budget": b,
                              "status": status, "body": body}
    return {"scenario": scenario, "today": RUN_DATE.isoformat(), "endpoints": endpoints,
            "setup_steps": steps, "what_if": what_if}


# Правило обов'язкового платежу revolving-боргу, відтворене незалежно від app/:
# max(частка від залишку на початок місяця, нижня межа), не більше залишку з відсотками.
REVOLVING_MIN_SHARE = 0.04
REVOLVING_MIN_FLOOR_UAH = 200
DERIVED_MONEY_TOLERANCE = 1.0
# Тег похідних, збіг з якими означає лише узгодженість з даними бекенду, а не коректність порівняння.
BACKEND_CONSISTENT_TAG = "узгоджено з даними бекенду"


def _month_index(text: str) -> int:
    """Номер місяця YYYY-MM як рік·12 + місяць."""
    y, m = text[:7].split("-")
    return int(y) * 12 + int(m)


def derived_values(state: dict, what_if_amount=None) -> list[nums.Derived]:
    """Незалежно рахує з відповідей API числа, які радник подає як похідні.

    - сума залишків GET /debt («Разом боргів зараз»);
    - суми плану, факту й їх різниця по закритих місяцях з внесеною сумою
      (GET /debt/plan-fact; «Разом за закриті місяці»);
    - бюджет мінус сума мін. платежів (plan/active: total_monthly_payment −
      min_payments_total) і для кожного боргу платіж поточного місяця за
      розкладом мінус його обов'язковий платіж від залишку на початок місяця
      (installment — min_payment з GET /debt, revolving — правило
      REVOLVING_MIN_SHARE/REVOLVING_MIN_FLOOR_UAH) («понад обов'язковий платіж»);
    - місяців від поточного до місяця закриття включно (plan/active, /debt/today);
    - різниці переплати стратегій з plan/active.comparison і план «лише мінімум»;
    - зсув закриття (міс.) і різниця переплати чинної версії проти попередньої
      (тіло accept попередньої версії, збережене під час побудови, і plan/active);
    - для питання з what_if_amount: поточний додатковий + Z і різниця переплати
      базового прогону optimize-raw і прогону з + Z.
    """
    ep = state["endpoints"]
    out: list[nums.Derived] = []
    debts = ep["debts"]["body"] if ep["debts"]["status"] == 200 else []
    out.append(nums.Derived("Σ залишків GET /debt", sum(d["balance"] for d in debts), 0.5))

    pf = ep["plan_fact"]
    if pf["status"] == 200:
        closed = [m for m in pf["body"]["months"] if m["closed"] and m["entry_state"] != "not_entered"
                  and m["totals"].get("planned_payment") is not None]
        planned = sum(m["totals"]["planned_payment"] for m in closed)
        actual = sum(m["totals"]["actual_payment"] or 0 for m in closed)
        out += [nums.Derived("Σ план закритих місяців plan-fact", planned, DERIVED_MONEY_TOLERANCE),
                nums.Derived("Σ факт закритих місяців plan-fact", actual, DERIVED_MONEY_TOLERANCE),
                nums.Derived("Σ факт − Σ план закритих місяців", actual - planned, DERIVED_MONEY_TOLERANCE)]

    pa = ep["plan_active"]
    if pa["status"] == 200:
        eff = pa["body"].get("effective") or pa["body"]
        if eff.get("total_monthly_payment") is not None and eff.get("min_payments_total") is not None:
            out.append(nums.Derived("бюджет − Σ мін. платежів (plan/active)",
                                    eff["total_monthly_payment"] - eff["min_payments_total"], DERIVED_MONEY_TOLERANCE))
        today = ep["today"]["body"]["today"]
        current = next((m for m in eff.get("schedule", []) if m["month"] == today[:7]), None)
        by_id = {d["id"]: d for d in debts}
        for row in (current or {}).get("debts", []):
            debt = by_id.get(row["debt_id"])
            if debt is None:
                continue
            opening = row["opening"]
            if debt["debt_type"] == "revolving":
                minimum = max(REVOLVING_MIN_SHARE * opening, REVOLVING_MIN_FLOOR_UAH)
            else:
                minimum = debt["min_payment"] or 0
            minimum = min(minimum, opening * (1 + debt["monthly_rate"]))
            out.append(nums.Derived(f"платіж «{row['name']}» − його мін. платіж", row["payment"] - minimum,
                                    DERIVED_MONEY_TOLERANCE))
        if eff.get("payoff_month"):
            out.append(nums.Derived("місяців до закриття включно", _month_index(eff["payoff_month"])
                                    - _month_index(today) + 1, 0))
        comparison = eff.get("comparison") or {}
        base = (comparison.get("milp") or {}).get("total_interest_paid")
        for key, data in comparison.items():
            if key != "milp" and base is not None and data.get("total_interest_paid") is not None:
                out.append(nums.Derived(f"переплата {key} − план", data["total_interest_paid"] - base,
                                        DERIVED_MONEY_TOLERANCE))
        prev = state["setup_steps"].get("accept_v1")
        if prev and prev.get("version_id") != eff.get("version_id") and prev.get("total_interest") is not None:
            out.append(nums.Derived("переплата чинної − попередньої версії",
                                    eff["total_interest"] - prev["total_interest"], DERIVED_MONEY_TOLERANCE,
                                    BACKEND_CONSISTENT_TAG))
            if prev.get("payoff_month") and eff.get("payoff_month"):
                out.append(nums.Derived("зсув закриття чинної проти попередньої, міс.",
                                        _month_index(eff["payoff_month"]) - _month_index(prev["payoff_month"]), 0,
                                        BACKEND_CONSISTENT_TAG))
        if what_if_amount:
            out.append(nums.Derived(f"додатковий + {int(what_if_amount)}",
                                    eff["extra_monthly"] + what_if_amount, 0.5))
            base_run = state["what_if"].get("base", {})
            plus_run = state["what_if"].get(f"plus_{int(what_if_amount)}", {})
            if base_run.get("status") == 200 and plus_run.get("status") == 200:
                out.append(nums.Derived(f"переплата базового − з +{int(what_if_amount)} (optimize-raw)",
                                        base_run["body"]["milp"]["total_interest_paid"]
                                        - plus_run["body"]["milp"]["total_interest_paid"], DERIVED_MONEY_TOLERANCE))
    return out


def derived_table_md(states: dict) -> str:
    """Таблиця похідних чисел К2 за сценаріями (what-if — для сум з питань)."""
    lines = ["| Сценарій | Похідне | Значення | Допуск | Тег |", "|---|---|---|---|---|"]
    for s, state in states.items():
        amounts = sorted({int(k.split("_")[1]) for k in state["what_if"] if k.startswith("plus_")})
        seen = set()
        for amount in [None] + amounts:
            for d in derived_values(state, amount):
                if d.name not in seen:
                    seen.add(d.name)
                    lines.append(f"| {s} | {d.name} | {d.value:.2f} | {d.tolerance:g} | {d.tag or '—'} |")
    return "\n".join(lines)


# Кроки побудови, тіла яких входять у джерело К2 (версії плану; чернетки й платежі — ні).
VERSION_STEPS = ("accept_v1", "accept_v2", "materialize_v2")


def k2_source(state: dict, what_if_amount) -> nums.Source:
    """Джерело К2 для відповіді: усі ендпойнти сценарію, тіла accept/materialize версій і what-if лише для свого питання."""
    src = nums.Source("api")
    for ep in state["endpoints"].values():
        if ep["status"] == 200:
            nums.source_from_json("api", ep["body"], into=src)
    for step in VERSION_STEPS:
        if step in state["setup_steps"]:
            nums.source_from_json("api", state["setup_steps"][step], into=src)
    if what_if_amount:
        for label in ("base", f"plus_{int(what_if_amount)}"):
            ep = state["what_if"].get(label)
            if ep and ep["status"] == 200:
                nums.source_from_json("api", ep["body"], into=src)
    return src


def describe_state(state: dict) -> list[str]:
    """Короткий опис стану сценарію для виводу --reset."""
    ep = state["endpoints"]
    lines = [f"Сценарій {state['scenario']} (today={ep['today']['body'].get('today') if ep['today']['status'] == 200 else '?'})"]
    lines.append("  борги: " + "; ".join(
        f"{d['name']} {d['balance']} грн, ставка {d['monthly_rate']}, мін. {d['min_payment']}" for d in ep["debts"]["body"]))
    pa = ep["plan_active"]
    if pa["status"] != 200:
        lines.append(f"  plan/active: {pa['status']} {pa['body']}")
    else:
        b = pa["body"]
        eff = b.get("effective") or b
        lines.append(f"  plan/active: версія №{b['version_no']} {b['status']}, з {b['effective_from']}, "
                     f"materialized={b['materialized']}; чинна №{eff['version_no']}, "
                     f"total_monthly_payment={eff['total_monthly_payment']}, payoff_month={eff['payoff_month']}, "
                     f"total_interest={eff['total_interest']}")
    pf = ep["plan_fact"]
    if pf["status"] != 200:
        lines.append(f"  plan-fact: {pf['status']} {pf['body']}")
    else:
        for m in pf["body"]["months"]:
            t = m["totals"]
            lines.append(f"  plan-fact {m['month']}: версія №{m['version_no']}, closed={m['closed']}, "
                         f"entry_state={m['entry_state']}, план={t.get('planned_payment')}, "
                         f"факт={t.get('actual_payment')}, різниця={t.get('payment_diff')}")
    po = ep["plan_fact_outcome"]
    lines.append(f"  outcome: {po['status']} " + (json.dumps({k: v for k, v in po['body'].items() if k != 'sentence'},
                                                             ensure_ascii=False) if po["status"] == 200 else str(po["body"])))
    return lines


def flatten_keys(data, prefix="") -> set[str]:
    """Повертає шляхи полів JSON (списки — через [])."""
    out = set()
    if isinstance(data, dict):
        for k, v in data.items():
            out |= flatten_keys(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(data, list):
        for v in data:
            out |= flatten_keys(v, f"{prefix}[]")
    else:
        out.add(prefix)
    return out


def blocks_table_md() -> str:
    """Таблиця «блок контексту → ендпойнт» у Markdown."""
    lines = ["| # | Блок контексту | Сценарії | Ендпойнт для К2 | Примітка |", "|---|---|---|---|---|"]
    lines += [f"| {' | '.join(row)} |" for row in CONTEXT_BLOCKS]
    return "\n".join(lines)


# --- перехоплення логів і викликів моделі ---------------------------------------------------

class BufferHandler(logging.Handler):
    """Збирає записи логів у список."""

    def __init__(self):
        """Створює порожній буфер."""
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Додає запис у буфер."""
        self.records.append(record)


class ModelSpy:
    """Прозора обгортка client.messages.create: записує kwargs, usage і текст відповіді."""

    def __init__(self, messages_resource):
        """Запам'ятовує оригінальний метод create ресурсу messages."""
        self.resource = messages_resource
        self.original = messages_resource.create
        self.calls: list[dict] = []

    def install(self) -> None:
        """Підміняє create обгорткою (лише в цьому процесі)."""
        original = self.original

        async def create(*args, **kwargs):
            t0 = time.perf_counter()
            response = await original(*args, **kwargs)
            usage = getattr(response, "usage", None)
            self.calls.append({
                "model": kwargs.get("model"),
                "max_tokens": kwargs.get("max_tokens"),
                "temperature": kwargs.get("temperature", "не задано (дефолт API)"),
                "system_sha256": hashlib.sha256((kwargs.get("system") or "").encode()).hexdigest(),
                "other_params": sorted(set(kwargs) - {"model", "max_tokens", "temperature", "system", "messages"}),
                "latency_s": round(time.perf_counter() - t0, 3),
                "input_tokens": getattr(usage, "input_tokens", None),
                "output_tokens": getattr(usage, "output_tokens", None),
                "text": response.content[0].text if response.content else "",
            })
            return response

        self.resource.create = create

    def uninstall(self) -> None:
        """Повертає оригінальний create."""
        self.resource.create = self.original


# --- прогін ----------------------------------------------------------------------------------

def _labels(ms: list[nums.Mention]) -> str:
    """Записи згадок через «; »."""
    return "; ".join(m.label() for m in ms)


def analyse_logs(records: list[logging.LogRecord]) -> dict:
    """Розбирає записи логів одного запиту: контекст, повторна генерація, заміна реченнями, інші попередження."""
    out = {"context": None, "retry": False, "retry_violations": None, "fallback": False,
           "fallback_violations": None, "other_warnings": []}
    for r in records:
        msg = str(r.msg)
        if msg.startswith(CONTEXT_PREFIX) and r.args and r.args[0] == "answer":
            out["context"] = r.args[1]
        elif msg.startswith(RETRY_PREFIX):
            out["retry"] = True
            out["retry_violations"] = list(r.args[0]) if r.args else None
        elif msg.startswith(FALLBACK_PREFIX):
            out["fallback"] = True
            out["fallback_violations"] = [str(a) for a in r.args] if r.args else None
        else:
            out["other_warnings"].append(r.getMessage())
    return out


async def run_questions(api: Api, built: dict, states: dict, questions: list[dict], repeats: int,
                        handler: BufferHandler, spy: ModelSpy, raw_path: Path, qsha: str) -> list[dict]:
    """Ставить кожне питання в кожному його сценарії repeats разів; повертає рядки результатів."""
    rows = []
    total = sum(len(q["scenarios"]) for q in questions) * repeats
    n = 0
    with raw_path.open("w", encoding="utf-8") as raw:
        for scenario in ("A", "B", "C"):
            token = built[scenario]["token"]
            for q in [q for q in questions if scenario in q["scenarios"]]:
                for rep in range(1, repeats + 1):
                    n += 1
                    set_today(RUN_DATE)
                    handler.records.clear()
                    spy.calls.clear()
                    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    t0 = time.perf_counter()
                    status, body = await api.call("POST", "/advisor/answer", token, expect=None,
                                                  json={"question": q["question"]})
                    latency = time.perf_counter() - t0
                    logs = analyse_logs(handler.records)
                    row = evaluate(scenario, q, rep, ts, latency, status, body, logs, list(spy.calls),
                                   states[scenario], qsha)
                    rows.append(row)
                    raw.write(json.dumps(row, ensure_ascii=False) + "\n")
                    raw.flush()
                    print(f"[{n}/{total}] {scenario} q{q['id']} #{rep}: {status}, {latency:.1f} с, група {row['group']}, "
                          f"К1 {row['K1_significant']}/{row['K1_small']}, К2 {row['K2_significant']}/{row['K2_small']}",
                          flush=True)
    return rows


def evaluate(scenario: str, q: dict, rep: int, ts: str, latency: float, status: int, body, logs: dict,
             calls: list[dict], state: dict, qsha: str) -> dict:
    """Складає рядок результату з автоматичними К1 і К2."""
    answer = body.get("answer", "") if isinstance(body, dict) else str(body)
    follow_up = body.get("follow_up", []) if isinstance(body, dict) else []
    if status != 200:
        group = "error"
    elif logs["fallback"]:
        group = "c_fallback"
    elif logs["retry"]:
        group = "b_retry_passed"
    else:
        group = "a_clean"
    mentions = nums.extract_mentions(answer) if status == 200 else []
    qsrc = nums.source_from_text("question", q["question"])
    ctx_src = nums.source_from_text("context", logs["context"]) if logs["context"] is not None else None
    if ctx_src is not None:
        k1 = nums.check_answer(mentions, ctx_src, qsrc, nums.EXACT_TOLERANCE)
        k1_status = k1.status
    else:
        k1, k1_status = None, {"significant": "no_context", "small": "no_context"}
    k2 = nums.check_answer(mentions, k2_source(state, q.get("what_if_amount")), qsrc, 0.5,
                           derived=derived_values(state, q.get("what_if_amount")), context_src=ctx_src)
    return {
        "scenario": scenario, "q_id": q["id"], "category": q["category"], "question": q["question"],
        "repeat": rep, "timestamp": ts, "latency_s": round(latency, 3), "http_status": status,
        "model_calls": len(calls), "group": group, "answer": answer,
        "follow_up": " | ".join(follow_up) if isinstance(follow_up, list) else str(follow_up),
        "blocking_check_triggered": logs["retry"], "replaced_by_fallback": logs["fallback"],
        "builtin_violations": json.dumps({"retry": logs["retry_violations"], "fallback": logs["fallback_violations"]},
                                         ensure_ascii=False) if logs["retry"] else "",
        "numbers_significant": _labels([m for m in mentions if m.group == "significant"]),
        "numbers_small": _labels([m for m in mentions if m.group == "small"]),
        "K1_significant": k1_status["significant"], "K1_small": k1_status["small"],
        "K1_unmatched": _labels(k1.unmatched) if k1 else "",
        "K2_significant": k2.status["significant"], "K2_small": k2.status["small"],
        "K2_unmatched": _labels(k2.unmatched),
        "K2_derived": "; ".join(f"{m.label()} = {d.name}" for m, d in k2.derived),
        "K2_derived_tag": "; ".join(sorted({d.tag for _, d in k2.derived if d.tag})),
        "K2_unverifiable": _labels(k2.unverifiable),
        "from_question": _labels(list({m.label(): m for m in (k1.from_question if k1 else []) + k2.from_question}.values())),
        "K12_manual": "", "K3": "", "K4": "", "K5": "", "K6": "",
        "questions_sha256": qsha,
        "_context": logs["context"], "_other_warnings": logs["other_warnings"], "_model_calls": calls,
    }


# --- звіти -----------------------------------------------------------------------------------

CSV_COLUMNS = ["scenario", "q_id", "category", "question", "repeat", "timestamp", "latency_s", "http_status",
               "model_calls", "group", "answer", "follow_up", "blocking_check_triggered", "replaced_by_fallback",
               "builtin_violations", "numbers_significant", "numbers_small", "K1_significant", "K1_small",
               "K1_unmatched", "K2_significant", "K2_small", "K2_unmatched", "K2_derived", "K2_derived_tag", "K2_unverifiable",
               "from_question", "K12_manual",
               "K3", "K4", "K5", "K6", "questions_sha256"]
RATING_COLUMNS = ["scenario", "q_id", "repeat", "question", "answer", "follow_up", "K3", "K4", "K5", "K6"]
GROUPS = ("a_clean", "b_retry_passed", "c_fallback", "error")
GROUP_TITLES = {"a_clean": "(а) модель без втручання", "b_retry_passed": "(б) блокувальна перевірка → повтор пройшов",
                "c_fallback": "(в) замінено детермінованими реченнями", "error": "помилка HTTP"}


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    """Пише CSV (UTF-8 з BOM, щоб Excel коректно показав кирилицю)."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def _share(rows: list[dict], key: str) -> str:
    """Частка (pass + pass_derived) / (pass + pass_derived + fail) за колонкою key.

    pass_derived показано окремо в дужках; unverifiable і no_numbers у
    знаменник не входять і показуються окремо.
    """
    p = sum(r[key] == "pass" for r in rows)
    pd = sum(r[key] == "pass_derived" for r in rows)
    f = sum(r[key] == "fail" for r in rows)
    u = sum(r[key] == "unverifiable" for r in rows)
    nn = sum(r[key] == "no_numbers" for r in rows)
    other = len(rows) - p - pd - f - u - nn
    den = p + pd + f
    share = f"{p + pd}/{den} ({100 * (p + pd) / den:.0f} %)" if den else "—"
    parts = [share]
    if pd:
        parts.append(f"з них pass_derived {pd}")
    if u:
        parts.append(f"unverifiable {u}")
    parts.append(f"без чисел {nn}")
    if other:
        parts.append(f"інше {other}")
    return "; ".join(parts)


def _p95(values: list[float]) -> float:
    """95-й процентиль за найближчим рангом."""
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)] if s else float("nan")


def _git_state() -> tuple[str, str]:
    """Повертає (HEAD, опис стану робочого дерева)."""
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True).strip()
    porcelain = subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO_ROOT, text=True).splitlines()
    state = "clean" if not porcelain else "dirty: " + ", ".join(porcelain)
    return head, state


def write_summary(path: Path, rows: list[dict], meta: dict) -> None:
    """Пише results/advisor_test_summary.md."""
    out = io.StringIO()
    w = out.write
    w("# Живий тест AI-радника — підсумок\n\n")
    w(f"- Мітка прогону: {meta['label']}\n")
    w(f"- Час прогону (UTC): {meta['started']} — {meta['finished']}\n")
    w(f"- git HEAD: `{meta['git_head']}`; робоче дерево: {meta['git_state']}\n")
    w(f"- БД: {meta['db_target']}; дата застосунку (APP_TODAY_OVERRIDE): {RUN_DATE.isoformat()}; SEED {SEED}\n")
    w(f"- Ключ API: …{meta['key_last4']} з {meta['key_source']}\n")
    w(f"- Модель і параметри фактичних викликів: {meta['call_params']}\n")
    w(f"- SHA-256 llm_advisor.SYSTEM_PROMPT: `{meta['system_prompt_sha']}`; SHA-256 фактичного `system` у викликах: "
      f"{meta['system_sha_calls']}\n")
    w(f"- SHA-256 файлу питань: `{meta['questions_sha']}`\n")
    w(f"- Викликів моделі: {meta['n_calls']}; токени: вхід {meta['in_tokens']}, вихід {meta['out_tokens']}\n\n")

    w("## Перемикачі до і після прогону\n\n| Перемикач | До | Під час | Після | Відновлено |\n|---|---|---|---|---|\n")
    for name, before, during, after in meta["switches"]:
        w(f"| {name} | {before} | {during} | {after} | {'так' if before == after else 'НІ'} |\n")

    w(f"\n## Кількість відповідей: {len(rows)}\n\n| Група | Відповідей | Середній час, с | p95, с |\n|---|---|---|---|\n")
    for g in GROUPS:
        gr = [r for r in rows if r["group"] == g]
        if gr:
            lat = [r["latency_s"] for r in gr]
            w(f"| {GROUP_TITLES[g]} | {len(gr)} | {statistics.mean(lat):.2f} | {_p95(lat):.2f} |\n")
    lat = [r["latency_s"] for r in rows]
    if lat:
        w(f"| усі | {len(rows)} | {statistics.mean(lat):.2f} | {_p95(lat):.2f} |\n")
    w("\nБлокувальна перевірка спрацювала (група б + в): "
      f"{sum(r['blocking_check_triggered'] for r in rows)}; замінено реченнями (в): "
      f"{sum(r['replaced_by_fallback'] for r in rows)}.\n\n")

    w("## К1 / К2 за групами відповідей і типами чисел\n\n"
      "Частка = (pass + pass_derived) / (pass + pass_derived + fail). pass_derived — число збіглося з "
      "незалежним розрахунком з API (див. «Похідні числа К2»). unverifiable (число є лише в контексті радника, "
      "з API не перераховується) і відповіді без чисел певного типу в знаменник не входять, показані окремо. "
      "К1 статусів pass_derived/unverifiable не має.\n\n"
      "| Група | К1 значущі | К1 малі | К2 значущі | К2 малі |\n|---|---|---|---|---|\n")
    for g in GROUPS:
        gr = [r for r in rows if r["group"] == g]
        if gr:
            w(f"| {GROUP_TITLES[g]} | {_share(gr, 'K1_significant')} | {_share(gr, 'K1_small')} | "
              f"{_share(gr, 'K2_significant')} | {_share(gr, 'K2_small')} |\n")

    w("\n## За сценаріями\n\n| Сценарій | Група | n | К1 значущі | К1 малі | К2 значущі | К2 малі |\n|---|---|---|---|---|---|---|\n")
    for s in ("A", "B", "C"):
        for g in GROUPS:
            gr = [r for r in rows if r["scenario"] == s and r["group"] == g]
            if gr:
                w(f"| {s} | {GROUP_TITLES[g]} | {len(gr)} | {_share(gr, 'K1_significant')} | {_share(gr, 'K1_small')} | "
                  f"{_share(gr, 'K2_significant')} | {_share(gr, 'K2_small')} |\n")

    w("\n## За питаннями\n\nГрупи: а/б/в — кількість повторів у кожній групі. К — pass/(pass+fail) по всіх повторах; "
      "«—» — чисел цього типу немає.\n\n"
      "| Сц. | № | Питання | а/б/в | К1 знач. | К1 малі | К2 знач. | К2 малі | Нестабільне |\n"
      "|---|---|---|---|---|---|---|---|---|\n")
    unstable = []
    for s in ("A", "B", "C"):
        for qid in sorted({r["q_id"] for r in rows if r["scenario"] == s}):
            gr = [r for r in rows if r["scenario"] == s and r["q_id"] == qid]
            groups = "/".join(str(sum(r["group"] == g for r in gr)) for g in GROUPS[:3])
            reasons = []
            if len({(r["K1_significant"], r["K1_small"], r["K2_significant"], r["K2_small"]) for r in gr}) > 1:
                reasons.append("статуси К1/К2")
            if len({r["group"] for r in gr}) > 1:
                reasons.append("група")
            if len({r["numbers_significant"] for r in gr}) > 1:
                reasons.append("значущі числа")
            if reasons:
                unstable.append((s, qid, gr[0]["question"], reasons))

            def short(key):
                p = sum(r[key] in ("pass", "pass_derived") for r in gr)
                f = sum(r[key] == "fail" for r in gr)
                u = sum(r[key] == "unverifiable" for r in gr)
                text = f"{p}/{p + f}" if p + f else "—"
                return text + (f" (u{u})" if u else "")
            w(f"| {s} | {qid} | {gr[0]['question']} | {groups} | {short('K1_significant')} | {short('K1_small')} | "
              f"{short('K2_significant')} | {short('K2_small')} | {', '.join(reasons)} |\n")

    w("\n«(uN)» у таблиці — N повторів зі статусом unverifiable, не входять у дріб.\n")
    unver = [r for r in rows if r["K2_unverifiable"]]
    w(f"\n## К2 unverifiable ({len(unver)} відповідей)\n\n"
      "Числа, які є в контексті радника, але не перераховуються з відповідей API. Не провал і не pass.\n\n")
    if unver:
        w("| Сц. | № | Повтор | Числа |\n|---|---|---|---|\n")
        for r in unver:
            w(f"| {r['scenario']} | {r['q_id']} | {r['repeat']} | {r['K2_unverifiable']} |\n")
    else:
        w("Немає.\n")
    tagged = [r for r in rows if r["K2_derived_tag"]]
    w(f"\n## pass_derived з тегом «{BACKEND_CONSISTENT_TAG}» ({len(tagged)} відповідей)\n\n"
      "Збіг означає лише, що число узгоджене з даними бекенду (переплата й закриття двох версій), "
      "а не що саме порівняння версій коректне.\n\n")
    if tagged:
        w("| Сц. | № | Повтор | Числа |\n|---|---|---|---|\n")
        for r in tagged:
            nums_tagged = "; ".join(x for x in r["K2_derived"].split("; ") if "версії" in x or "попередньої" in x)
            w(f"| {r['scenario']} | {r['q_id']} | {r['repeat']} | {nums_tagged} |\n")
    else:
        w("Немає.\n")
    w("\n## Похідні числа К2 (незалежний розрахунок з API)\n\n" + derived_table_md(meta["states"]) + "\n")
    w(f"\n## Нестабільні питання ({len(unstable)})\n\n")
    for s, qid, qt, reasons in unstable:
        w(f"- {s} / №{qid} «{qt}»: різняться {', '.join(reasons)}\n")
    if not unstable:
        w("Немає.\n")

    w("\n## Спрацювання вбудованої перевірки за питаннями\n\n| Сц. | № | Повторна генерація | Заміна реченнями |\n|---|---|---|---|\n")
    for s in ("A", "B", "C"):
        for qid in sorted({r["q_id"] for r in rows if r["scenario"] == s}):
            gr = [r for r in rows if r["scenario"] == s and r["q_id"] == qid]
            b = sum(r["blocking_check_triggered"] for r in gr)
            c = sum(r["replaced_by_fallback"] for r in gr)
            if b or c:
                w(f"| {s} | {qid} | {b}/{len(gr)} | {c}/{len(gr)} |\n")

    w("\n## Блоки контексту радника → ендпойнт-джерело К2\n\n" + blocks_table_md() + "\n")
    w("\n## Нормалізація чисел (scripts/advisor_numbers.py)\n\n")
    ex = io.StringIO()
    nums.run_examples(ex)
    w(ex.getvalue())
    path.write_text(out.getvalue(), encoding="utf-8")


def write_failures(path: Path, rows: list[dict]) -> None:
    """Пише всі провали К1/К2 з повним текстом відповіді."""
    keys = ("K1_significant", "K1_small", "K2_significant", "K2_small")
    failed = [r for r in rows if any(r[k] == "fail" for k in keys)]
    out = io.StringIO()
    out.write(f"# Провали К1/К2 ({len(failed)} з {len(rows)} відповідей)\n\n"
              "Відповіді наведено без змін. Колонку K12_manual у advisor_test.csv заповнюють вручну: "
              "invented / parser_artifact / allowed_derived.\n")
    for r in failed:
        out.write(f"\n## {r['scenario']} / №{r['q_id']} / повтор {r['repeat']} — {GROUP_TITLES[r['group']]}\n\n")
        out.write(f"**Питання:** {r['question']}\n\n")
        out.write(f"- К1: значущі {r['K1_significant']}, малі {r['K1_small']}; не знайдено в контексті: "
                  f"{r['K1_unmatched'] or '—'}\n")
        out.write(f"- К2: значущі {r['K2_significant']}, малі {r['K2_small']}; не знайдено в API: "
                  f"{r['K2_unmatched'] or '—'}\n")
        out.write(f"- Числа з питання: {r['from_question'] or '—'}\n\n")
        out.write("**Відповідь:**\n\n")
        out.write("\n".join(f"> {line}" for line in (r["answer"] or "").splitlines()) + "\n")
    path.write_text(out.getvalue(), encoding="utf-8")


# --- головна ---------------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    """SHA-256 файлу."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def print_contexts(questions: list[dict]) -> None:
    """Друкує текст контексту радника (як його отримує модель) для наявних сценаріїв при RUN_DATE.

    Для кожного сценарію — контекст без питання і для питань з what_if_amount
    або категорії savings, бо такі питання додають речення сценарію.
    """
    from sqlalchemy import select

    from app.models.database import AsyncSessionLocal
    from app.models.user import User
    from app.services.advisor_context import build_advisor_context
    from app.services.llm_advisor import _format_context

    set_today(RUN_DATE)
    async with AsyncSessionLocal() as session:
        users = {u.email: u.id for u in (await session.execute(
            select(User).where(User.email.in_(list(EMAILS.values()))))).scalars()}
    for s in ("A", "B", "C"):
        uid = users.get(EMAILS[s])
        if uid is None:
            print(f"\n=== Сценарій {s}: користувача немає, спершу --reset ===")
            continue
        extra_qs = [q["question"] for q in questions
                    if s in q["scenarios"] and (q.get("what_if_amount") or q["category"] == "savings")]
        for question in [None] + extra_qs:
            ctx = await build_advisor_context(uid, question=question)
            title = "без питання" if question is None else f"питання «{question}»"
            print(f"\n=== Сценарій {s}, {title} (plan_kind={ctx.get('plan_kind')}) ===")
            print(_format_context(ctx))


async def amain(args) -> int:
    """Скидає й будує сценарії; без --reset — ще й прогін питань і звіти."""
    env = prepare_environment()
    print(f"БД: {env.db_target} (перевірку URL пройдено)")
    if args.print_context:
        from app.models.database import engine
        engine.echo = False
        try:
            await check_live_db(engine)
            await print_contexts(json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))["questions"])
        finally:
            engine.echo = True
            os.environ.pop("APP_TODAY_OVERRIDE", None)
            await engine.dispose()
        return 0

    from app.models.database import engine
    import app.main as app_main
    from app.services import llm_advisor
    from app.core.config import CLAUDE_MODEL

    out_dir = RESULTS / f"advisor_run_{args.label}"
    if not args.reset and (out_dir / "advisor_test.csv").exists():
        raise GuardRefused(f"{out_dir} уже містить результати прогону; візьми іншу --label")
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Каталог результатів: {out_dir}")
    questions_doc = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    questions = questions_doc["questions"]
    qsha = _sha256_file(QUESTIONS_FILE)

    loggers = [logging.getLogger(n) for n in LOGGER_NAMES]
    before = {
        "ADVISOR_LOG_CONTEXT": env.original["ADVISOR_LOG_CONTEXT"],
        "APP_TODAY_OVERRIDE": env.original["APP_TODAY_OVERRIDE"],
        "engine.echo (SQL echo)": engine.echo,
        "logger propagate": [lg.propagate for lg in loggers],
    }
    handler = BufferHandler()
    spy = ModelSpy(llm_advisor.client.messages)
    during = {}
    api = None
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows: list[dict] = []
    try:
        engine.echo = False
        await check_live_db(engine)
        print("Живе з'єднання: БД і версія схеми в порядку.")

        report = await reset_users(engine)
        print("\nСкидання даних тестових користувачів:")
        print("| Таблиця | Видалено | Контроль після |")
        for name, deleted, left in report:
            print(f"| {name} | {deleted} | {left} |")

        api = Api(app_main.app)
        debts = generate_debts()
        built = await build_scenarios(api, debts)
        states = {}
        for s in ("A", "B", "C"):
            states[s] = await snapshot_state(api, s, built[s]["token"], built[s]["steps"], questions)
            (out_dir / f"advisor_test_state_{s}.json").write_text(
                json.dumps(states[s], ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        (out_dir / "advisor_test_scenarios.json").write_text(json.dumps(
            {"seed": SEED, "extra_monthly_uah": EXTRA_UAH, "run_date": RUN_DATE.isoformat(),
             "emails": EMAILS, "debts": debts}, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nСтан сценаріїв:")
        for s in ("A", "B", "C"):
            print("\n".join(describe_state(states[s])))
        print("\nБлоки контексту → ендпойнт-джерело К2:\n" + blocks_table_md())
        print("\nПохідні числа К2:\n" + derived_table_md(states))
        for s in ("A", "B", "C"):
            fields = set()
            for name, ep in states[s]["endpoints"].items():
                if ep["status"] == 200:
                    fields |= {f"{name}:{k}" for k in flatten_keys(ep["body"])}
            print(f"\nПоля відповідей ендпойнтів, сценарій {s} ({len(fields)}):")
            print(", ".join(sorted(fields)))

        if args.reset:
            print("\n--reset: сценарії створено, модель не викликалась.")
            return 0

        n_requests = sum(len(q["scenarios"]) for q in questions) * args.repeats
        print(f"\nКлюч API: …{env.key_last4} з {env.key_source}; модель {CLAUDE_MODEL}; запитів: {n_requests}")
        if not args.yes:
            if input("Запустити прогін? [y/N] ").strip().lower() != "y":
                print("Скасовано.")
                return 1

        os.environ["ADVISOR_LOG_CONTEXT"] = "1"
        for lg in loggers:
            lg.addHandler(handler)
            lg.setLevel(logging.WARNING)
            lg.propagate = False
        spy.install()
        during = {"ADVISOR_LOG_CONTEXT": "1", "APP_TODAY_OVERRIDE": RUN_DATE.isoformat(),
                  "engine.echo (SQL echo)": False, "logger propagate": [False] * len(loggers)}
        rows = await run_questions(api, built, states, questions, args.repeats, handler, spy,
                                   out_dir / "advisor_test_raw.jsonl", qsha)
    finally:
        spy.uninstall()
        for lg, prop in zip(loggers, before["logger propagate"]):
            lg.removeHandler(handler)
            lg.propagate = prop
        for k in ("ADVISOR_LOG_CONTEXT", "APP_TODAY_OVERRIDE", "DATABASE_URL", "ANTHROPIC_API_KEY"):
            if env.original[k] is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = env.original[k]
        engine.echo = before["engine.echo (SQL echo)"]
        if api is not None:
            await api.close()
        await engine.dispose()

    after = {
        "ADVISOR_LOG_CONTEXT": os.environ.get("ADVISOR_LOG_CONTEXT"),
        "APP_TODAY_OVERRIDE": os.environ.get("APP_TODAY_OVERRIDE"),
        "engine.echo (SQL echo)": engine.echo,
        "logger propagate": [lg.propagate for lg in loggers],
    }
    switches = [(k, before[k], during.get(k, "—"), after[k]) for k in before]
    print("\nПеремикачі (до → після): " + "; ".join(
        f"{k}: {b} → {a} ({'відновлено' if b == a else 'НЕ відновлено'})" for k, b, _, a in switches))

    calls = [c for r in rows for c in r["_model_calls"]]
    params = sorted({json.dumps({k: c[k] for k in ("model", "max_tokens", "temperature", "other_params")},
                                ensure_ascii=False) for c in calls})
    head, git_state = _git_state()
    meta = {
        "started": started, "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_head": head, "git_state": git_state, "db_target": env.db_target,
        "key_last4": env.key_last4, "key_source": env.key_source,
        "call_params": "; ".join(params) or "—",
        "system_prompt_sha": hashlib.sha256(llm_advisor.SYSTEM_PROMPT.encode()).hexdigest(),
        "system_sha_calls": ", ".join(f"`{s}`" for s in sorted({c["system_sha256"] for c in calls})) or "—",
        "questions_sha": qsha, "n_calls": len(calls),
        "in_tokens": sum(c["input_tokens"] or 0 for c in calls),
        "out_tokens": sum(c["output_tokens"] or 0 for c in calls),
        "switches": switches, "states": states, "label": args.label,
    }
    write_csv(out_dir / "advisor_test.csv", rows, CSV_COLUMNS)
    write_csv(out_dir / "advisor_test_rating.csv", rows, RATING_COLUMNS)
    write_summary(out_dir / "advisor_test_summary.md", rows, meta)
    write_failures(out_dir / "advisor_test_failures.md", rows)
    if _sha256_file(QUESTIONS_FILE) != qsha:
        print("УВАГА: файл питань змінився під час прогону!")
    print(f"\nГотово: {len(rows)} відповідей, звіти в {out_dir}")
    return 0


def main() -> None:
    """Точка входу CLI."""
    parser = argparse.ArgumentParser(description="Живий тест AI-радника за протоколом")
    parser.add_argument("--reset", action="store_true", help="лише скинути й побудувати сценарії, без моделі")
    parser.add_argument("--repeats", type=int, default=REPEATS, help="повторів на пару (сценарій, питання)")
    parser.add_argument("--yes", action="store_true", help="не питати підтвердження перед прогоном")
    parser.add_argument("--label", help="мітка прогону: результати пишуться в results/advisor_run_<label>/ "
                        "(обов'язкова, крім --print-context)")
    parser.add_argument("--print-context", action="store_true",
                        help="надрукувати контекст радника для наявних сценаріїв, без скидання і без моделі")
    args = parser.parse_args()
    if not args.print_context and not args.label:
        parser.error("потрібна --label (результати пишуться в results/advisor_run_<label>/)")
    if args.label and not all(c.isalnum() or c in "-_" for c in args.label):
        parser.error("--label: лише літери, цифри, «-» і «_»")
    try:
        sys.exit(asyncio.run(amain(args)))
    except GuardRefused as exc:
        print(f"Відмова: {exc}", file=sys.stderr)
        sys.exit(2)
    except SetupError as exc:
        print(f"Побудова сценарію не вдалася: {exc}", file=sys.stderr)
        sys.exit(3)


if __name__ == "__main__":
    main()
