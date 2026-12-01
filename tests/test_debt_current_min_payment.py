"""
Поле current_min_payment у GET /debt: обов'язковий платіж боргу на сьогодні за debt_rules.

Сума полів активних боргів дорівнює min_payments_total_uah, який рахує
POST /debt/optimize для того самого «сьогодні»: revolving — 4 % від залишку
або 200 грн, але не більше боргу з відсотками; installment — фіксований
min_payment; у погашеного (неактивного) боргу поле порожнє.
"""
from datetime import date

import pytest

from app.api.debt import (
    DebtCreateRequest,
    DebtUpdateRequest,
    ExtraPaymentRequest,
    create_debt,
    list_debts,
    optimize_with_extra,
    update_debt,
)

TODAY = date(2026, 12, 2)


async def _create(db_session, user, **fields):
    return await create_debt(DebtCreateRequest(**fields), current_user=user, db=db_session, today=TODAY)


async def _debts(db_session, user):
    await _create(db_session, user, name="Картка", balance=38670.23, monthly_rate=0.0305, debt_type="revolving")
    await _create(db_session, user, name="Мала картка", balance=3000.0, monthly_rate=0.04, debt_type="revolving")
    await _create(db_session, user, name="Залишок картки", balance=100.0, monthly_rate=0.04, debt_type="revolving")
    await _create(db_session, user, name="Кредит", balance=84706.25, monthly_rate=0.0212,
                  debt_type="installment", min_payment=3650.0)
    await _create(db_session, user, name="Розстрочка 0 %", balance=10000.0, monthly_rate=0.0,
                  debt_type="installment", min_payment=833.33)


async def test_current_min_payment_per_debt(db_session, real_user):
    await _debts(db_session, real_user)
    by_name = {d.name: d.current_min_payment
               for d in await list_debts(current_user=real_user, db=db_session, today=TODAY)}
    assert by_name["Картка"] == pytest.approx(38670.23 * 0.04)
    assert by_name["Мала картка"] == pytest.approx(200.0), "поріг 200 грн"
    assert by_name["Залишок картки"] == pytest.approx(104.0), "не більше боргу з відсотками"
    assert by_name["Кредит"] == pytest.approx(3650.0)
    assert by_name["Розстрочка 0 %"] == pytest.approx(833.33)


async def test_sum_equals_optimize_budget(db_session, real_user):
    await _debts(db_session, real_user)
    debts = await list_debts(current_user=real_user, db=db_session, today=TODAY)
    response = await optimize_with_extra(ExtraPaymentRequest(extra_monthly_uah=1500.0), current_user=real_user,
                                         db=db_session, months=36, today=TODAY)
    total = sum(d.current_min_payment for d in debts)
    assert total == pytest.approx(response["min_payments_total_uah"], abs=1e-6)
    assert total + 1500.0 == pytest.approx(response["total_monthly_payment_uah"], abs=1e-6)


async def test_inactive_debt_has_no_current_min_payment(db_session, real_user):
    debt = await _create(db_session, real_user, name="Погашений", balance=500.0, monthly_rate=0.0,
                         debt_type="installment", min_payment=100.0)
    await update_debt(debt.id, DebtUpdateRequest(is_active=False), current_user=real_user, db=db_session,
                      today=TODAY)
    debts = await list_debts(current_user=real_user, db=db_session, include_inactive=True, today=TODAY)
    assert [d.current_min_payment for d in debts if d.id == debt.id] == [None]
