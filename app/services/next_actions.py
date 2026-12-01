"""
Рушій «наступних дій» головного екрана: кроки знайомства і щомісячні дії.

Чисті функції без звернень до БД. Вхід — UserContext, зібраний з даних
(home_context.build_user_context); прогрес кроку визначається з даних, а
окремо зберігаються лише явні рішення користувача (StepState). Обов'язкові
кроки — «борги» (або «боргів немає») і «прийняття плану»; решта рекомендовані.
Щомісячні дії з'являються лише за наявності чинного прийнятого плану.
"""
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from app.services.debt_ledger import MONTHS_NOMINATIVE, month_name

# Дозволені явні рішення для кожного кроку; ключі — білий список POST /steps/{step_key}.
ALLOWED_STATUSES: dict[str, frozenset[str]] = {
    "import": frozenset({"skipped"}),
    "debts": frozenset({"declared_none"}),
    "capacity": frozenset({"seen", "dismissed"}),
    "categorize": frozenset({"skipped"}),
    "assets": frozenset({"skipped"}),
}
STEP_STATUSES = ("skipped", "declared_none", "seen", "dismissed")

# «Можеш платити більше»: стільки останніх повних місяців поспіль вільний потік
# мінус додатковий платіж плану був не меншим за поріг.
CAN_PAY_MORE_MARGIN_UAH = 500
CAN_PAY_MORE_MONTHS = 3

PRIORITY_PAY_DUE = 100
PRIORITY_ENTER_PAYMENTS = 97
PRIORITY_BEHIND_PLAN = 95
PRIORITY_CAN_PAY_MORE = 20


@dataclass(frozen=True)
class StepState:
    """Явне рішення користувача щодо кроку: статус і, для dismissed, дата, до якої крок прихований."""
    status: str
    dismissed_until: date | None = None


@dataclass(frozen=True)
class DuePayment:
    """Плановий платіж боргу в поточному місяці (копійки)."""
    debt_id: str
    name: str
    planned_kop: int
    paid_kop: int
    remaining_kop: int


@dataclass(frozen=True)
class UnresolvedMonth:
    """Закритий місяць без внесених платежів; editable — чи його ще можна змінювати."""
    month: date
    editable: bool


@dataclass(frozen=True)
class UserContext:
    """Агреговані дані користувача, з яких обчислюються кроки й дії.

    behind_plan_kop — відставання від плану по закритих місяцях (> 0 — відстає).
    capacity_above_plan_months — None, якщо спроможність неможливо обчислити.
    """
    tx_count: int
    uncategorized_count: int
    active_debts: int
    active_assets: int
    has_accepted_plan: bool
    step_state: dict[str, StepState]
    today: date
    plan_in_force: bool = False
    due_this_month: tuple[DuePayment, ...] = ()
    behind_plan_kop: int = 0
    unresolved_months: tuple[UnresolvedMonth, ...] = ()
    capacity_above_plan_months: int | None = None


@dataclass(frozen=True)
class Secondary:
    """Єдина додаткова кнопка картки: підпис і статус для POST /steps/{key}."""
    label: str
    status: str


@dataclass(frozen=True)
class Action:
    """Картка дії на головному екрані."""
    key: str
    kind: Literal["onboarding", "monthly"]
    title: str
    reason: str
    route: str
    priority: int
    required: bool
    severity: Literal["info", "warning"] = "info"
    secondary: Secondary | None = None


@dataclass(frozen=True)
class StepStatus:
    """Крок знайомства для смуги прогресу: status — done / current / pending / skipped."""
    key: str
    title: str
    status: str
    required: bool


@dataclass(frozen=True)
class _Step:
    key: str
    title: str
    reason: str
    route: str
    priority: int
    required: bool
    secondary: Secondary | None = field(default=None)


_STEPS = (
    _Step("import", "Додай транзакції", "Транзакції показують, скільки грошей лишається після витрат.",
          "/onboarding", 90, False, Secondary("Додам вручну", "skipped")),
    _Step("debts", "Внеси свої борги", "Без боргів план погашення не скласти.",
          "/debts?add=1", 85, True),
    _Step("capacity", "Подивись, скільки лишалося після платежів",
          "Це історія твоїх місяців: вона допоможе обрати посильну суму.",
          "/capacity", 83, False, Secondary("Не зараз", "dismissed")),
    _Step("plan", "Склади й прийми план", "План показує, скільки й за яким боргом платити щомісяця.",
          "/debts#plan", 80, True),
    _Step("categorize", "Розбери транзакції без категорії",
          "Так витрати й доходи рахуються точніше.",
          "/transactions?category=pending", 70, False, Secondary("Пропустити", "skipped")),
    _Step("assets", "Додай заощадження", "Радник врахує їх, коли відповідатиме про борги.",
          "/assets?add=1", 40, False, Secondary("Пропустити", "skipped")),
)


def _status(ctx: UserContext, key: str) -> str | None:
    state = ctx.step_state.get(key)
    return state.status if state else None


def _snoozed(ctx: UserContext, key: str) -> bool:
    """Крок прихований кнопкою «Не зараз» до дати, що ще не настала."""
    state = ctx.step_state.get(key)
    return bool(state and state.status == "dismissed" and state.dismissed_until and state.dismissed_until > ctx.today)


def _applicable(ctx: UserContext, key: str) -> bool:
    if key == "capacity":
        return ctx.active_debts > 0 and ctx.tx_count > 0
    if key == "plan":
        return ctx.active_debts > 0
    if key == "categorize":
        return ctx.uncategorized_count > 0 or _status(ctx, key) == "skipped"
    return True


def _done_by_data(ctx: UserContext, key: str) -> bool:
    if key == "import":
        return ctx.tx_count > 0
    if key == "debts":
        return ctx.active_debts > 0
    if key == "capacity":
        return _status(ctx, key) == "seen"
    if key == "plan":
        return ctx.has_accepted_plan
    if key == "categorize":
        return ctx.uncategorized_count == 0
    if key == "assets":
        return ctx.active_assets > 0
    return False


def _skipped(ctx: UserContext, key: str) -> bool:
    """Крок закрито явним рішенням без даних: skipped, declared_none або чинне «Не зараз»."""
    status = _status(ctx, key)
    if status in ("skipped", "declared_none"):
        return status in ALLOWED_STATUSES.get(key, ())
    return _snoozed(ctx, key)


def _in_progress(ctx: UserContext, key: str) -> bool:
    """Чи крок входить у смугу прогресу.

    capacity і plan входять завжди, крім випадку «боргів немає» без боргів, щоб
    знаменник не змінювався після внесення боргів; поки їхні дані недоступні,
    вони мають статус pending і картки не дають. Решта — як для карток.
    """
    if key in ("capacity", "plan"):
        return not (ctx.active_debts == 0 and _status(ctx, "debts") == "declared_none")
    return _applicable(ctx, key)


def onboarding_steps(ctx: UserContext) -> list[StepStatus]:
    """Повертає кроки знайомства зі статусами для смуги прогресу.

    Порядок — за пріоритетом. current — перший невиконаний і не пропущений
    крок, для якого вже можна показати картку; крок без потрібних даних
    (capacity, plan до боргів) — pending.
    """
    result: list[StepStatus] = []
    current_set = False
    for step in sorted(_STEPS, key=lambda s: -s.priority):
        if not _in_progress(ctx, step.key):
            continue
        if _done_by_data(ctx, step.key):
            status = "done"
        elif _skipped(ctx, step.key):
            status = "skipped"
        elif not _applicable(ctx, step.key):
            status = "pending"
        elif not current_set:
            status, current_set = "current", True
        else:
            status = "pending"
        result.append(StepStatus(step.key, step.title, status, step.required))
    return result


def onboarding_complete(ctx: UserContext) -> bool:
    """Чи виконано обидва обов'язкові кроки: борги (або «боргів немає») і прийнятий план, якщо він застосовний."""
    debts_ok = ctx.active_debts > 0 or _status(ctx, "debts") == "declared_none"
    plan_ok = not _applicable(ctx, "plan") or ctx.has_accepted_plan
    return debts_ok and plan_ok


def group_uah(kop: int) -> str:
    """Копійки як цілі гривні з пробілом між тисячами (половина — вгору): «2 400»."""
    uah = (abs(kop) + 50) // 100
    return f"{uah:,}".replace(",", " ")


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " і " + items[-1]


def months_text(months: list[date]) -> str:
    """Перелік місяців для тексту: «жовтень 2026 р.», «серпень і вересень 2026 р.» (рік один раз, якщо спільний)."""
    months = sorted(months)
    if len({m.year for m in months}) == 1:
        return f"{_join([MONTHS_NOMINATIVE[m.month - 1] for m in months])} {months[0].year} р."
    return _join([month_name(m) for m in months])


def _monthly_actions(ctx: UserContext) -> list[Action]:
    actions: list[Action] = []
    unpaid = [p for p in ctx.due_this_month if p.remaining_kop > 0]
    if unpaid:
        top = max(unpaid, key=lambda p: (p.remaining_kop, p.name))
        total = sum(p.remaining_kop for p in unpaid)
        if len(unpaid) == 1:
            reason = "Це плановий платіж цього місяця."
        else:
            reason = f"Ще платежів цього місяця: {len(unpaid)}, разом {group_uah(total)} грн."
        actions.append(Action("pay_due", "monthly", f"Сплати {group_uah(top.remaining_kop)} грн — {top.name}",
                              reason, "/debts", PRIORITY_PAY_DUE, False))

    editable = sorted(m.month for m in ctx.unresolved_months if m.editable)
    if editable:
        actions.append(Action(
            "enter_payments", "monthly",
            f"Внеси платежі за {months_text(editable)}",
            "Поки їх немає, не видно, чи йдеш за планом.",
            "/debts", PRIORITY_ENTER_PAYMENTS, False,
        ))

    if ctx.behind_plan_kop > 0:
        actions.append(Action(
            "behind_plan", "monthly", f"Ти відстаєш від плану на {group_uah(ctx.behind_plan_kop)} грн",
            "Так виходить за внесеними платежами закритих місяців.",
            "/debts#plan-fact", PRIORITY_BEHIND_PLAN, False, severity="warning",
        ))

    months = ctx.capacity_above_plan_months
    if months is not None and months >= CAN_PAY_MORE_MONTHS:
        actions.append(Action(
            "can_pay_more", "monthly", "Можеш платити більше — переглянути план?",
            f"Останні {CAN_PAY_MORE_MONTHS} місяці після платежів лишалося понад {CAN_PAY_MORE_MARGIN_UAH} грн.",
            "/capacity", PRIORITY_CAN_PAY_MORE, False,
        ))
    return actions


def compute_next_actions(ctx: UserContext) -> list[Action]:
    """Повертає дії головного екрана, відсортовані за пріоритетом (спадання), за рівності — за ключем.

    Кроки знайомства: застосовні, не виконані за даними, не пропущені й не
    приховані «Не зараз». Щомісячні дії — лише коли прийнятий план чинний у
    поточному місяці. Закриті місяці без платежів, які вже не можна змінити,
    дії не дають.
    """
    actions: list[Action] = []
    for step in _STEPS:
        if not _applicable(ctx, step.key) or _done_by_data(ctx, step.key) or _skipped(ctx, step.key):
            continue
        actions.append(Action(step.key, "onboarding", step.title, step.reason, step.route, step.priority,
                              step.required, secondary=step.secondary))
    if ctx.has_accepted_plan and ctx.plan_in_force:
        actions.extend(_monthly_actions(ctx))
    return sorted(actions, key=lambda a: (-a.priority, a.key))
