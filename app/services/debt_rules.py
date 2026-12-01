"""
Правило мінімального платежу за боргом.

Одне правило для MILP (milp_optimizer.py), евристик (debt_optimizer.py),
бюджету плану (API боргів, радник) і розбивки витрат (forecasting.py):

- revolving (кредитна картка, кредитний ліміт): max(4 % балансу на початок
  місяця до нарахування відсотків, 200 грн); Debt.min_payment не заповнюється;
- installment (розстрочка, кредит): фіксований Debt.min_payment;
- в обох випадках не більше суми боргу з відсотками цього місяця, поки борг
  активний: якщо мінімум більший, борг гаситься повністю.

min_payment_lower_bounds задає нижні межі мінімуму й працює як з числами, так
і з лінійними виразами PuLP (у MILP — коефіцієнти обмежень). debt_min_payment
рахує з них число для конкретного балансу.

fit_payments_to_budget переводить платежі місяця плану в цілі копійки так, щоб
їхня сума не перевищувала бюджет у копійках.
"""
from decimal import ROUND_HALF_UP, Decimal

REVOLVING_MIN_RATE = 0.04
REVOLVING_MIN_FLOOR = 200

# Похибка float-арифметики суми платежів місяця, грн.
FLOAT_EPS_UAH = 1e-6


def min_payment_lower_bounds(debt_type: str, balance_start, min_payment: float | None) -> list:
    """Повертає нижні межі мінімального платежу; мінімум — найбільша з них.

    Args:
        debt_type: "revolving" або "installment".
        balance_start: Баланс на початок місяця до нарахування відсотків — число
            або лінійний вираз PuLP.
        min_payment: Фіксований мінімальний платіж installment-боргу.

    Returns:
        Для revolving — [4 % від balance_start, 200]; для installment —
        [min_payment або 0].
    """
    if debt_type == "revolving":
        return [REVOLVING_MIN_RATE * balance_start, REVOLVING_MIN_FLOOR]
    return [min_payment or 0]


def debt_min_payment(debt_type: str, balance_start: float, monthly_rate: float,
                     min_payment: float | None) -> float:
    """Повертає обов'язковий мінімальний платіж боргу за місяць.

    Найбільша з min_payment_lower_bounds, але не більше balance_start · (1 +
    monthly_rate) — суми боргу з відсотками цього місяця. Для погашеного боргу 0.

    Args:
        debt_type: "revolving" або "installment".
        balance_start: Баланс на початок місяця до нарахування відсотків, грн.
        monthly_rate: Місячна ставка (0.03 = 3 %).
        min_payment: Фіксований мінімальний платіж installment-боргу.
    """
    if balance_start <= 0:
        return 0.0
    required = max(min_payment_lower_bounds(debt_type, balance_start, min_payment))
    return min(required, balance_start * (1 + monthly_rate))


def to_kop(value) -> int:
    """Переводить суму в гривнях у цілі копійки, half-up."""
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def fit_payments_to_budget(payments: dict[str, float], monthly_budget: float,
                           priority: list[str], keep_overspend: bool = True) -> dict[str, int]:
    """Переводить платежі місяця в цілі копійки, не перевищуючи бюджет.

    Кожен платіж і бюджет переводяться в копійки через to_kop. Якщо неокруглена
    сума не більша за бюджет (з точністю FLOAT_EPS_UAH), а сума в копійках
    більша за бюджет у копійках, надлишок від округлення знімається з платежів
    боргів у порядку priority, з кожного не більше за його платіж. Якщо
    неокруглена сума більша за бюджет і keep_overspend=True, платежі лишаються
    як є; з keep_overspend=False надлишок знімається завжди.

    Args:
        payments: Платежі місяця за назвою боргу, грн.
        monthly_budget: Місячний бюджет, грн.
        priority: Назви боргів у порядку, в якому з них знімається надлишок.
        keep_overspend: Не коригувати платежі, неокруглена сума яких більша за бюджет.

    Returns:
        Платежі місяця в копійках за назвою боргу.
    """
    kop = {name: to_kop(p) for name, p in payments.items()}
    if keep_overspend and sum(payments.values()) > monthly_budget + FLOAT_EPS_UAH:
        return kop
    excess = sum(kop.values()) - to_kop(monthly_budget)
    for name in priority:
        if excess <= 0:
            break
        cut = min(excess, kop[name])
        kop[name] -= cut
        excess -= cut
    return kop
