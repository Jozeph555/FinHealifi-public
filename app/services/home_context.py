"""
Збирає UserContext і підсумок для головного екрана з БД; лише читає дані.

Лічильники — агрегатні запити (транзакції в пам'ять не завантажуються).
Числа плану, платежів місяця, неузгоджених місяців і історичної
спроможності беруться з наявних сервісів план-факту (debt_plan_versions,
debt_outcome) і калькулятора спроможності (affordability). Кожен із цих
блоків виконується окремо в SAVEPOINT: виняток у ньому пишеться в журнал, а
відповідна група даних лишається порожньою, решта контексту збирається далі.
"""
import logging
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset
from app.models.debt import Debt
from app.models.milp_plan import MilpPlan
from app.models.transaction import Transaction
from app.models.user_step_state import UserStepState
from app.services import affordability
from app.services import debt_ledger as ledger
from app.services import debt_outcome
from app.services import debt_plan_versions as versions_service
from app.services.next_actions import (
    CAN_PAY_MORE_MARGIN_UAH,
    DuePayment,
    StepState,
    UnresolvedMonth,
    UserContext,
)

logger = logging.getLogger(__name__)

# Скільки повних місяців історії брати для «можеш платити більше».
CAPACITY_HISTORY_MONTHS = 12
MIN_CAPACITY_MONTHS = 3


@dataclass(frozen=True)
class HomeData:
    """Контекст правил і підсумок головного екрана.

    summary — None, поки немає активних боргів; has_plan — чи є в користувача
    прийнятий план або хоча б одна чернетка.
    """
    context: UserContext
    summary: dict | None
    has_plan: bool = False


async def _guarded(db: AsyncSession, name: str, coro_factory, default):
    """Виконує блок у SAVEPOINT; за винятку пише його в журнал і повертає default."""
    try:
        async with db.begin_nested():
            return await coro_factory()
    except Exception:
        logger.exception("GET /home: блок «%s» не обчислено", name)
        return default


def capacity_above_plan_months(history: dict, extra_uah: float) -> int | None:
    """Кількість останніх повних місяців поспіль, у яких fcf − extra ≥ CAN_PAY_MORE_MARGIN_UAH.

    Args:
        history: Результат affordability.historical_free_cash_flow.
        extra_uah: Додатковий платіж чинного плану, грн.

    Returns:
        Кількість місяців або None, якщо використано менше MIN_CAPACITY_MONTHS
        місяців чи дані застарілі.
    """
    if history.get("data_stale") or history.get("n_months_used", 0) < MIN_CAPACITY_MONTHS:
        return None
    count = 0
    for row in reversed(history["months"]):
        if row["fcf_uah"] - extra_uah >= CAN_PAY_MORE_MARGIN_UAH:
            count += 1
        else:
            break
    return count


async def _counts(db: AsyncSession, user_id: str) -> tuple[int, int, int, int]:
    tx_count, uncategorized = (await db.execute(
        select(func.count(), func.count().filter(Transaction.category == "pending"))
        .select_from(Transaction).where(Transaction.user_id == user_id)
    )).one()
    active_debts = (await db.execute(
        select(func.count()).select_from(Debt).where(Debt.user_id == user_id, Debt.is_active == True)  # noqa: E712
    )).scalar_one()
    active_assets = (await db.execute(
        select(func.count()).select_from(Asset).where(Asset.user_id == user_id, Asset.is_active == True)  # noqa: E712
    )).scalar_one()
    return tx_count, uncategorized, active_debts, active_assets


async def load_step_states(db: AsyncSession, user_id: str) -> dict[str, StepState]:
    """Повертає збережені рішення користувача щодо кроків: step_key → StepState."""
    rows = (await db.execute(select(UserStepState).where(UserStepState.user_id == user_id))).scalars().all()
    return {r.step_key: StepState(r.status, r.dismissed_until) for r in rows}


async def build_home_data(db: AsyncSession, user_id: str, today: date) -> HomeData:
    """Збирає UserContext і підсумок головного екрана.

    Args:
        db: Сесія БД.
        user_id: Id користувача.
        today: Поточна дата (deps.get_today).

    Returns:
        HomeData з контекстом для next_actions і словником summary (суми — грн).
    """
    tx_count, uncategorized, active_debts, active_assets = await _counts(db, user_id)
    step_state = await load_step_states(db, user_id)
    current = ledger.month_start(today)

    versions = await versions_service.user_versions(db, user_id)
    accepted = next((v for v in versions if v.status == "accepted"), None)
    in_force = next((v for v in versions if versions_service.version_covers(v, current)), None)

    due: tuple[DuePayment, ...] = ()
    behind_kop = 0
    month_totals: dict | None = None
    unresolved: tuple[UnresolvedMonth, ...] = ()
    capacity_months: int | None = None

    if accepted is not None and in_force is not None:
        async def _plan_fact():
            return await versions_service.plan_fact(db, user_id, None, None, today)

        fact = await _guarded(db, "план-факт", _plan_fact, None)
        if fact is not None:
            month = next((m for m in fact["months"] if m["month"] == current), None)
            if month is not None:
                month_totals = month["totals"]
                due = tuple(
                    DuePayment(r["debt_id"], r["name"], r["planned_payment_kop"], r["actual_payment_kop"] or 0,
                               r["remaining_to_plan_kop"] or 0)
                    for r in month["debts"] if r["planned_payment_kop"] is not None
                )
            behind_kop = max(0, -(fact["cumulative"]["payment_diff_kop"] or 0))

        async def _unresolved():
            outcome = await debt_outcome.plan_outcome(db, user_id, today)
            return tuple(UnresolvedMonth(m, not versions_service.month_locked(versions, m))
                         for m in outcome["unresolved_months"])

        unresolved = await _guarded(db, "неузгоджені місяці", _unresolved, ())

        if tx_count > 0:
            extra_uah = ledger.kop_to_uah(in_force.extra_monthly_kop) or 0.0

            async def _capacity():
                history = await affordability.historical_free_cash_flow(
                    db, user_id, extra_uah, CAPACITY_HISTORY_MONTHS, today=today)
                return capacity_above_plan_months(history, extra_uah)

            capacity_months = await _guarded(db, "спроможність", _capacity, None)

    context = UserContext(
        tx_count=tx_count,
        uncategorized_count=uncategorized,
        active_debts=active_debts,
        active_assets=active_assets,
        has_accepted_plan=accepted is not None,
        step_state=step_state,
        today=today,
        plan_in_force=in_force is not None,
        due_this_month=due,
        behind_plan_kop=behind_kop,
        unresolved_months=unresolved,
        capacity_above_plan_months=capacity_months,
    )

    summary = None
    if active_debts > 0:
        async def _total_debt():
            states = await ledger.active_debt_states(db, user_id, today)
            return sum(s.balance_kop for s in states)

        total_kop = await _guarded(db, "загальний борг", _total_debt, None)
        payoff_version = in_force or accepted
        payoff = None
        if payoff_version is not None and payoff_version.months_to_payoff:
            payoff = ledger.format_month(
                ledger.add_months(payoff_version.effective_from, payoff_version.months_to_payoff - 1))
        summary = {
            "total_debt": ledger.kop_to_uah(total_kop) if total_kop is not None else None,
            "due_this_month": ledger.kop_to_uah(month_totals["planned_payment_kop"])
            if month_totals and month_totals["planned_payment_kop"] is not None else None,
            "paid_this_month": ledger.kop_to_uah(month_totals["actual_payment_kop"] or 0)
            if month_totals and month_totals["planned_payment_kop"] is not None else None,
            "payoff_date": payoff,
        }
    has_plan = accepted is not None or (await db.execute(
        select(MilpPlan.id).where(MilpPlan.user_id == user_id).limit(1)
    )).first() is not None
    return HomeData(context=context, summary=summary, has_plan=has_plan)
