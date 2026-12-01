"""
categorize_transaction: надходження з категорією витрат за правилом йде в pending.

Для категорії витрат, знайденої за MCC або за ключовим словом в описі, додатна
сума дає (None, "pending"), а від'ємна — ту саму категорію витрат з методом
правила. Так надходження (повернення, переказ від людини) не рахується як
витрата.
"""
import pytest

from app.services.mcc_mapping import INCOME_CATEGORIES, categorize_transaction

GROCERY_MCC = 5411
RENT_DESCRIPTION = "Оренда квартири за березень, вул. Вишнева"


@pytest.mark.parametrize("mcc, description, expense_category, method", [
    (GROCERY_MCC, "Супермаркет Зерно", "Продукти", "mcc"),
    (None, RENT_DESCRIPTION, "Житло та комунальні", "keyword"),
])
def test_rule_expense_category_for_positive_amount_is_pending(mcc, description, expense_category, method):
    assert expense_category not in INCOME_CATEGORIES

    assert categorize_transaction(mcc, description, -45_000) == (expense_category, method)
    assert categorize_transaction(mcc, description, 45_000) == (None, "pending")
