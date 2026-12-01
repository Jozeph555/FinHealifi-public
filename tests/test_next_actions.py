"""
Юніт-тести рушія наступних дій (app/services/next_actions.py) на контекстах без БД.

Кроки знайомства (пріоритети, природні залежності, «боргів немає», «Не зараз»),
одна кнопка на картці, щомісячні дії (pay_due, enter_payments для
редагованих місяців і без картки для заблокованих, behind_plan без дублів,
can_pay_more з фактичним поясненням), смуга прогресу по застосовних кроках.
"""
from dataclasses import replace
from datetime import date

from app.services.next_actions import (
    CAN_PAY_MORE_MARGIN_UAH,
    CAN_PAY_MORE_MONTHS,
    DuePayment,
    StepState,
    UnresolvedMonth,
    UserContext,
    compute_next_actions,
    onboarding_complete,
    onboarding_steps,
)

TODAY = date(2026, 11, 14)


def _ctx(**kw) -> UserContext:
    base = dict(tx_count=0, uncategorized_count=0, active_debts=0, active_assets=0, has_accepted_plan=False,
                step_state={}, today=TODAY)
    base.update(kw)
    return UserContext(**base)


def _planned(**kw) -> UserContext:
    """Користувач після знайомства: борги, транзакції, активи, прийнятий і чинний план, спроможність переглянуто."""
    base = dict(tx_count=120, active_debts=2, active_assets=1, has_accepted_plan=True, plan_in_force=True,
                step_state={"capacity": StepState("seen")})
    base.update(kw)
    return _ctx(**base)


def _keys(ctx) -> list[str]:
    return [a.key for a in compute_next_actions(ctx)]


def _action(ctx, key):
    return next(a for a in compute_next_actions(ctx) if a.key == key)


# --- знайомство ---------------------------------------------------------------------------------

def test_new_user_import_first_and_debts_present():
    keys = _keys(_ctx())
    assert keys[0] == "import"
    assert "debts" in keys
    assert "plan" not in keys and "capacity" not in keys


def test_transactions_without_debts_offer_debts_and_optional_categorize():
    actions = compute_next_actions(_ctx(tx_count=50, uncategorized_count=7))
    keys = [a.key for a in actions]
    assert keys[0] == "debts"
    assert "categorize" in keys and "import" not in keys
    assert _action(_ctx(tx_count=50, uncategorized_count=7), "categorize").required is False


def test_no_categorize_without_uncategorized_transactions():
    assert "categorize" not in _keys(_ctx(tx_count=50, uncategorized_count=0))


def test_debts_without_transactions_offer_plan_not_capacity():
    keys = _keys(_ctx(active_debts=2))
    assert "plan" in keys
    assert "capacity" not in keys
    assert "debts" not in keys


def test_debts_and_transactions_offer_capacity_then_plan():
    keys = _keys(_ctx(active_debts=2, tx_count=40))
    assert keys.index("capacity") < keys.index("plan")


def test_declared_no_debts_completes_onboarding_without_capacity_and_plan():
    ctx = _ctx(tx_count=40, step_state={"debts": StepState("declared_none")})
    keys = _keys(ctx)
    assert "capacity" not in keys and "plan" not in keys and "debts" not in keys
    assert onboarding_complete(ctx) is True
    assert {s.key for s in onboarding_steps(ctx)}.isdisjoint({"capacity", "plan"})


def test_declared_none_is_overridden_by_real_debts():
    ctx = _ctx(active_debts=1, step_state={"debts": StepState("declared_none")})
    assert "plan" in _keys(ctx)
    assert onboarding_complete(ctx) is False


def test_required_steps_are_only_debts_and_plan():
    ctx = _ctx(active_debts=1, tx_count=10, uncategorized_count=3)
    required = {a.key for a in compute_next_actions(ctx) if a.required}
    assert required == {"plan"}
    assert {a.key for a in compute_next_actions(_ctx()) if a.required} == {"debts"}


def test_skipped_steps_are_hidden():
    ctx = _ctx(step_state={"import": StepState("skipped"), "assets": StepState("skipped")})
    keys = _keys(ctx)
    assert "import" not in keys and "assets" not in keys


def test_onboarding_none_when_plan_accepted():
    assert onboarding_complete(_planned()) is True


# --- «Не зараз» ---------------------------------------------------------------------------------

def test_dismissed_until_future_hides_and_past_shows_again():
    base = dict(active_debts=1, tx_count=10)
    hidden = _ctx(**base, step_state={"capacity": StepState("dismissed", date(2026, 11, 21))})
    assert "capacity" not in _keys(hidden)
    shown = _ctx(**base, step_state={"capacity": StepState("dismissed", date(2026, 11, 14))})
    assert "capacity" in _keys(shown)
    expired = _ctx(**base, step_state={"capacity": StepState("dismissed", date(2026, 10, 1))})
    assert "capacity" in _keys(expired)


# --- одна кнопка на картці ---------------------------------------------------------------------

def test_single_secondary_button_per_card():
    ctx = _ctx(tx_count=10, uncategorized_count=3, active_debts=1)
    ctx_new = _ctx()
    buttons = {a.key: a.secondary for a in compute_next_actions(ctx) + compute_next_actions(ctx_new)}
    assert (buttons["import"].label, buttons["import"].status) == ("Додам вручну", "skipped")
    assert (buttons["capacity"].label, buttons["capacity"].status) == ("Не зараз", "dismissed")
    assert (buttons["categorize"].label, buttons["categorize"].status) == ("Пропустити", "skipped")
    assert (buttons["assets"].label, buttons["assets"].status) == ("Пропустити", "skipped")
    assert buttons["debts"] is None and buttons["plan"] is None


def test_monthly_cards_have_no_button():
    ctx = _planned(
        due_this_month=(DuePayment("d1", "Кредитка А", 240_000, 0, 240_000),),
        behind_plan_kop=120_000,
        unresolved_months=(UnresolvedMonth(date(2026, 9, 1), True),),
        capacity_above_plan_months=4,
    )
    monthly = [a for a in compute_next_actions(ctx) if a.kind == "monthly"]
    assert {a.key for a in monthly} == {"pay_due", "behind_plan", "enter_payments", "can_pay_more"}
    assert all(a.secondary is None for a in monthly)


# --- щомісячні ----------------------------------------------------------------------------------

def test_plan_accepted_unpaid_payment_gives_pay_due_and_no_onboarding():
    ctx = _planned(due_this_month=(
        DuePayment("d1", "Кредитка А", 240_000, 0, 240_000),
        DuePayment("d2", "Розстрочка Б", 100_000, 40_000, 60_000),
    ))
    actions = compute_next_actions(ctx)
    assert actions[0].key == "pay_due"
    assert actions[0].title == "Сплати 2 400 грн — Кредитка А"
    assert "3 000 грн" in actions[0].reason
    assert onboarding_complete(ctx) is True


def test_fully_paid_month_gives_no_pay_due():
    ctx = _planned(due_this_month=(DuePayment("d1", "Кредитка А", 240_000, 240_000, 0),))
    assert "pay_due" not in _keys(ctx)


def test_monthly_actions_need_plan_in_force():
    ctx = _planned(plan_in_force=False, due_this_month=(DuePayment("d1", "Кредитка А", 1, 0, 1),),
                   behind_plan_kop=100)
    assert {"pay_due", "behind_plan"}.isdisjoint(_keys(ctx))


def test_behind_plan_after_closed_month_is_warning():
    action = _action(_planned(behind_plan_kop=120_000), "behind_plan")
    assert action.severity == "warning"
    assert action.title == "Ти відстаєш від плану на 1 200 грн"


def test_editable_unresolved_month_gives_enter_payments_to_debts_page():
    ctx = _planned(unresolved_months=(UnresolvedMonth(date(2026, 10, 1), True),))
    action = _action(ctx, "enter_payments")
    assert action.title == "Внеси платежі за жовтень 2026 р."
    assert action.route == "/debts"


def test_several_unresolved_months_in_one_card():
    ctx = _planned(unresolved_months=(UnresolvedMonth(date(2026, 9, 1), True),
                                      UnresolvedMonth(date(2026, 8, 1), True)))
    assert _keys(ctx).count("enter_payments") == 1
    assert _action(ctx, "enter_payments").title == "Внеси платежі за серпень і вересень 2026 р."


def test_locked_unresolved_month_gives_no_card():
    ctx = _planned(unresolved_months=(UnresolvedMonth(date(2026, 7, 1), False),))
    assert compute_next_actions(ctx) == []


def test_locked_month_is_left_out_of_enter_payments_title():
    ctx = _planned(unresolved_months=(UnresolvedMonth(date(2026, 7, 1), False),
                                      UnresolvedMonth(date(2026, 10, 1), True)))
    assert _action(ctx, "enter_payments").title == "Внеси платежі за жовтень 2026 р."


def test_unresolved_month_only_gives_enter_payments_not_behind_plan():
    # Місяць без платежів не дає відомої розбіжності, тож behind_plan_kop = 0.
    ctx = _planned(unresolved_months=(UnresolvedMonth(date(2026, 10, 1), True),), behind_plan_kop=0)
    keys = _keys(ctx)
    assert "enter_payments" in keys and "behind_plan" not in keys


def test_unresolved_and_behind_in_different_months_give_both_cards():
    ctx = _planned(unresolved_months=(UnresolvedMonth(date(2026, 10, 1), True),), behind_plan_kop=50_000)
    keys = _keys(ctx)
    assert keys.count("enter_payments") == 1 and keys.count("behind_plan") == 1
    assert keys.index("enter_payments") < keys.index("behind_plan")


def test_enter_payments_and_pay_due_are_separate_cards():
    ctx = _planned(due_this_month=(DuePayment("d1", "Кредитка А", 100_000, 0, 100_000),),
                   unresolved_months=(UnresolvedMonth(date(2026, 10, 1), True),))
    actions = compute_next_actions(ctx)
    assert [a.key for a in actions][:2] == ["pay_due", "enter_payments"]
    assert "жовтень" not in actions[0].title and "Кредитка А" not in actions[1].title


def test_can_pay_more_hidden_when_unknown():
    assert "can_pay_more" not in _keys(_planned(capacity_above_plan_months=None))
    assert "can_pay_more" not in _keys(_planned(capacity_above_plan_months=CAN_PAY_MORE_MONTHS - 1))


def test_can_pay_more_reason_is_a_fact():
    action = _action(_planned(capacity_above_plan_months=CAN_PAY_MORE_MONTHS), "can_pay_more")
    assert action.reason == (f"Останні {CAN_PAY_MORE_MONTHS} місяці після платежів лишалося понад "
                             f"{CAN_PAY_MORE_MARGIN_UAH} грн.")
    assert action.priority < _action(_planned(behind_plan_kop=1), "behind_plan").priority


def test_actions_sorted_by_priority_desc():
    ctx = _ctx(tx_count=10, uncategorized_count=3, active_debts=1)
    priorities = [a.priority for a in compute_next_actions(ctx)]
    assert priorities == sorted(priorities, reverse=True)


# --- смуга прогресу -----------------------------------------------------------------------------

def test_onboarding_steps_statuses_before_debts():
    ctx = _ctx(tx_count=10, step_state={"assets": StepState("skipped")})
    steps = {s.key: s.status for s in onboarding_steps(ctx)}
    assert steps == {"import": "done", "debts": "current", "capacity": "pending", "plan": "pending",
                     "assets": "skipped"}


def _progress(ctx):
    steps = onboarding_steps(ctx)
    return sum(1 for s in steps if s.status in ("done", "skipped")), len(steps)


def test_onboarding_denominator_is_stable_when_debts_added():
    assert _progress(_ctx()) == (0, 5)
    assert _progress(_ctx(active_debts=1)) == (1, 5)
    assert _progress(_ctx(active_debts=1, tx_count=10)) == (2, 5)


def test_capacity_and_plan_pending_without_debts_have_no_cards():
    ctx = _ctx()
    statuses = {s.key: s.status for s in onboarding_steps(ctx)}
    assert statuses["capacity"] == statuses["plan"] == "pending"
    assert {"capacity", "plan"}.isdisjoint(_keys(ctx))
    # Без транзакцій capacity лишається pending і після боргів, а current — перший крок із карткою.
    steps = {s.key: s.status for s in onboarding_steps(_ctx(active_debts=1))}
    assert steps["capacity"] == "pending" and steps["import"] == "current"


def test_declared_none_removes_capacity_and_plan_from_progress():
    ctx = _ctx(step_state={"debts": StepState("declared_none")})
    assert {s.key for s in onboarding_steps(ctx)} == {"import", "debts", "assets"}
    assert onboarding_complete(ctx) is True


def test_onboarding_steps_current_is_first_open_by_priority():
    steps = onboarding_steps(_ctx(active_debts=1, tx_count=10, uncategorized_count=2))
    assert [s.key for s in steps] == ["import", "debts", "capacity", "plan", "categorize", "assets"]
    assert [s.status for s in steps] == ["done", "done", "current", "pending", "pending", "pending"]


def test_snoozed_step_counts_as_skipped_in_progress():
    ctx = _ctx(active_debts=1, tx_count=10, step_state={"capacity": StepState("dismissed", date(2026, 12, 1))})
    steps = {s.key: s.status for s in onboarding_steps(ctx)}
    assert steps["capacity"] == "skipped"
    assert steps["plan"] == "current"


def test_context_is_not_mutated():
    ctx = _planned(due_this_month=(DuePayment("d1", "Кредитка А", 1, 0, 1),))
    before = replace(ctx)
    compute_next_actions(ctx)
    onboarding_steps(ctx)
    assert ctx == before
