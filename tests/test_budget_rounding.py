"""
Тести: платежі кожного місяця плану в цілих копійках не перевищують бюджет.

Сума платежів місяця з журналу і бюджет переводяться в копійки half-up
(uah_to_kop) і порівнюються як цілі, без допуску. Перевіряються
журнали avalanche, snowball і minimum на 12 боргах з бюджетом = сума мінімальних
платежів × 1,05, журнал MILP і запасний план: коли розв'язувач зупиняється за
лімітом часу, а avalanche витрачає бюджет повністю, на місці milp — avalanche з
fallback=True.

MILP: на портфелі, де неокруглені платежі CBC перевищують бюджет на частки
копійки, сума місяця в копійках не більша за бюджет; розв'язок, що перевищує
бюджет більше ніж на копійку, не вважається Optimal і замінюється avalanche.
Мінімальні платежі, більші за бюджет, і далі дають план без запасного варіанта.
"""
import random

import pulp
import pytest

import app.services.debt_optimizer as debt_optimizer
import app.services.milp_optimizer as milp_optimizer
from app.services.debt_ledger import uah_to_kop
from app.services.debt_optimizer import optimize_debt_repayment_async, simulate_strategy
from app.services.debt_rules import debt_min_payment
from app.services.milp_optimizer import optimize_milp

# 12 синтетичних боргів, бюджет = сума мінімальних × 1,05: avalanche витрачає
# бюджет повністю, а сума округлених платежів місяця більша за бюджет на 2 коп.
HARD_CASE_DEBTS = [
    {"name": "debt_1", "balance": 161570.1, "monthly_rate": 0.013160594599281086, "debt_type": "installment", "min_payment": 4000.27},
    {"name": "debt_2", "balance": 106219.68, "monthly_rate": 0.030384778470542745, "debt_type": "installment", "min_payment": 3869.73},
    {"name": "debt_3", "balance": 69051.35, "monthly_rate": 0.02893626740788424, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_4", "balance": 45277.74, "monthly_rate": 0.03129072046846427, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_5", "balance": 61334.23, "monthly_rate": 0.010837836423569147, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_6", "balance": 160828.67, "monthly_rate": 0.021730151039275947, "debt_type": "installment", "min_payment": 9619.87},
    {"name": "debt_7", "balance": 101136.51, "monthly_rate": 0.03228233410658248, "debt_type": "installment", "min_payment": 4102.74},
    {"name": "debt_8", "balance": 62101.13, "monthly_rate": 0.016738573299517234, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_9", "balance": 6964.53, "monthly_rate": 0.031166867271046127, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_10", "balance": 75009.1, "monthly_rate": 0.02239809948496525, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_11", "balance": 118141.76, "monthly_rate": 0.03564402179084499, "debt_type": "installment", "min_payment": 5261.65},
    {"name": "debt_12", "balance": 206785.12, "monthly_rate": 0.010957942531724189, "debt_type": "installment", "min_payment": 5393.68},
]
HARD_CASE_BUDGET = 47289.34
HARD_CASE_MONTHS = 60

# 4 синтетичні борги, на яких MILP за 24 міс. розв'язується за частки секунди,
# а окремо округлені платежі місяця перевищують бюджет на 1 коп.
MILP_DEBTS = [
    {"name": "debt_1", "balance": 23572.33, "monthly_rate": 0.0361, "debt_type": "installment", "min_payment": 1880.12},
    {"name": "debt_2", "balance": 65672.15, "monthly_rate": 0.0178, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_3", "balance": 20916.41, "monthly_rate": 0.033, "debt_type": "revolving", "min_payment": None},
    {"name": "debt_4", "balance": 249932.51, "monthly_rate": 0.0078, "debt_type": "installment", "min_payment": 5860.77},
]
MILP_BUDGET = 14565.76
MILP_MONTHS = 24

# 3 синтетичні борги (генератор scripts/analysis/milp_vs_heuristics.py, seed 42,
# портфель 70): у місяці 8 неокруглені платежі CBC більші за бюджет на 0,00001 грн,
# і окремо округлені платежі перевищують бюджет на 1 коп.
SOLVER_NOISE_DEBTS = [
    {"name": "synthetic_0", "balance": 25445.17, "monthly_rate": 0.0444, "min_payment": 1095.68, "debt_type": "installment"},
    {"name": "synthetic_1", "balance": 25080.92, "monthly_rate": 0.0117, "min_payment": None, "debt_type": "revolving"},
    {"name": "synthetic_2", "balance": 39899.61, "monthly_rate": 0.0373, "min_payment": 1498.43, "debt_type": "installment"},
]
SOLVER_NOISE_BUDGET = 4777.19
SOLVER_NOISE_MONTHS = 36


def _assert_months_within_budget(monthly_log: list[dict], budget: float) -> None:
    limit = uah_to_kop(budget)
    over = []
    for m in monthly_log:
        total = sum(uah_to_kop(p) for p in m["payments"].values())
        if total > limit:
            over.append((m["month"], total - limit))
    assert not over, f"місяці, де сума платежів більша за бюджет (місяць, перевищення в коп.): {over}"


def _synthetic_debts(rng: random.Random, n_debts: int) -> list[dict]:
    debts = []
    for k in range(n_debts):
        r = rng.uniform(0.08, 0.45) / 12
        if rng.random() < 0.5:
            debts.append({"name": f"debt_{k + 1}", "balance": round(rng.uniform(5_000, 80_000), 2),
                          "monthly_rate": r, "debt_type": "revolving", "min_payment": None})
        else:
            balance = round(rng.uniform(10_000, 250_000), 2)
            term = rng.randint(12, 60)
            debts.append({"name": f"debt_{k + 1}", "balance": balance, "monthly_rate": r,
                          "debt_type": "installment",
                          "min_payment": round(balance * r / (1 - (1 + r) ** -term), 2)})
    return debts


async def test_time_limit_on_hard_case_falls_back_to_avalanche_within_budget(monkeypatch):
    def _time_limited(*args):
        return {"strategy": "milp", "status": milp_optimizer.STATUS_TIME_LIMIT, "months_to_payoff": None,
                "total_interest_paid": 0.0, "monthly_log": [], "final_balances": {}}

    monkeypatch.setattr(debt_optimizer, "optimize_milp", _time_limited)
    strategies = await optimize_debt_repayment_async(HARD_CASE_DEBTS, HARD_CASE_BUDGET, HARD_CASE_MONTHS)

    milp = strategies["milp"]
    assert milp.get("fallback") is True
    assert milp["status"] == milp_optimizer.STATUS_TIME_LIMIT
    assert milp["monthly_log"] == strategies["avalanche"]["monthly_log"]
    _assert_months_within_budget(milp["monthly_log"], HARD_CASE_BUDGET)


@pytest.mark.parametrize("strategy", ["avalanche", "snowball", "minimum"])
@pytest.mark.parametrize("seed", range(5))
def test_heuristic_month_payments_within_budget_12_debts(seed, strategy):
    debts = _synthetic_debts(random.Random(seed), 12)
    budget = sum(debt_min_payment(d["debt_type"], d["balance"], d["monthly_rate"], d["min_payment"])
                 for d in debts) * 1.05
    result = simulate_strategy(debts, budget, 60, strategy)
    _assert_months_within_budget(result["monthly_log"], budget)


def test_milp_month_payments_within_budget():
    result = optimize_milp(MILP_DEBTS, MILP_BUDGET, MILP_MONTHS)
    assert result["status"] == "Optimal"
    _assert_months_within_budget(result["monthly_log"], MILP_BUDGET)


def test_milp_month_payments_within_budget_with_solver_noise():
    result = optimize_milp(SOLVER_NOISE_DEBTS, SOLVER_NOISE_BUDGET, SOLVER_NOISE_MONTHS)
    assert result["status"] == "Optimal"
    _assert_months_within_budget(result["monthly_log"], SOLVER_NOISE_BUDGET)


async def test_milp_solution_over_budget_by_more_than_a_kopeck_falls_back_to_avalanche(monkeypatch):
    """Платежі розв'язку CBC штучно завищено на 2 коп. кожен: розв'язок не Optimal, на місці milp — avalanche."""
    real_value = pulp.LpVariable.value

    def _inflated(self):
        value = real_value(self)
        if self.name.startswith("payment_") and value:
            return value + 0.02
        return value

    monkeypatch.setattr(pulp.LpVariable, "value", _inflated)
    strategies = await optimize_debt_repayment_async(SOLVER_NOISE_DEBTS, SOLVER_NOISE_BUDGET, SOLVER_NOISE_MONTHS)

    milp = strategies["milp"]
    assert milp["status"] != "Optimal"
    assert milp.get("fallback") is True
    assert milp["monthly_log"] == strategies["avalanche"]["monthly_log"]
    _assert_months_within_budget(milp["monthly_log"], SOLVER_NOISE_BUDGET)


async def test_minimums_over_budget_keep_no_plan():
    """Мінімальні платежі (1 500 + 400) більші за бюджет 1 000: мінімуми не зрізаються, запасного плану немає."""
    debts = [
        {"name": "Кредит", "balance": 30000.0, "monthly_rate": 0.02, "debt_type": "installment", "min_payment": 1500.0},
        {"name": "Картка", "balance": 10000.0, "monthly_rate": 0.03, "debt_type": "revolving", "min_payment": None},
    ]
    strategies = await optimize_debt_repayment_async(debts, 1000.0, 12)

    assert strategies["milp"]["status"] != "Optimal"
    assert "fallback" not in strategies["milp"]
    assert strategies["avalanche"]["monthly_log"][0]["payments"] == {"Кредит": 1500.0, "Картка": 400.0}
