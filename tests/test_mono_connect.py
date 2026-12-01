"""
POST /mono/connect: опис рахунків у відповіді (тип, валюта, останні 4 цифри картки).

Monobank підмінено вигаданою відповіддю client-info; нових запитів немає.
Перевіряється, що нові поля є, наявні поля не змінилися, а баланс, IBAN і
повна маска картки у відповідь не потрапляють.
"""
import uuid

import pytest
from sqlalchemy import select

import app.api.mono as mono_api
from app.api.mono import ConnectRequest, connect_monobank, currency_label, pan_last4
from app.models.account import Account


def _fake_client_info():
    suffix = uuid.uuid4().hex[:8]
    return {
        "name": "Тестовий Клієнт",
        "accounts": [
            {"id": f"fake-black-{suffix}", "type": "black", "currencyCode": 980, "balance": 1_234_500,
             "creditLimit": 0, "iban": "UA000000000000000000000000000", "maskedPan": ["000000******1234"]},
            {"id": f"fake-fop-{suffix}", "type": "fop", "currencyCode": 840, "balance": 50_000,
             "iban": "UA111111111111111111111111111", "maskedPan": []},
            {"id": f"fake-other-{suffix}", "type": "madeup", "currencyCode": 985, "balance": 7,
             "maskedPan": ["000000******9876"]},
        ],
    }


async def test_connect_returns_account_summaries_without_sensitive_fields(db_session, real_user, monkeypatch):
    info = _fake_client_info()

    async def fake_client_info(token):
        return info

    monkeypatch.setattr(mono_api, "get_client_info", fake_client_info)
    body = await connect_monobank(ConnectRequest(token="fake-token"), current_user=real_user, db=db_session)

    ids = [a["id"] for a in info["accounts"]]
    # Наявні поля не змінилися.
    assert body["account_ids"] == ids
    assert body["accounts_created"] == ids
    assert body["accounts_existing"] == []
    assert body["accounts_total"] == 3
    assert body["client_name"] == "Тестовий Клієнт"

    assert body["accounts"] == [
        {"id": ids[0], "type": "black", "currency": "UAH", "pan_last4": "1234"},
        {"id": ids[1], "type": "fop", "currency": "USD", "pan_last4": None},
        {"id": ids[2], "type": "madeup", "currency": "985", "pan_last4": "9876"},
    ]
    for acc in body["accounts"]:
        assert set(acc) == {"id", "type", "currency", "pan_last4"}
        assert "balance" not in acc and "iban" not in acc and "maskedPan" not in acc
    assert "balance" not in str(body) and "UA000000" not in str(body) and "******" not in str(body)

    saved = (await db_session.execute(select(Account.id).where(Account.user_id == real_user.id))).scalars().all()
    assert set(saved) == set(ids)


@pytest.mark.parametrize("code, expected", [(980, "UAH"), (840, "USD"), (978, "EUR"), (985, "985"),
                                            ("980", "UAH"), (None, None)])
def test_currency_label(code, expected):
    assert currency_label(code) == expected


@pytest.mark.parametrize("masked, expected", [(["000000******1234"], "1234"), ([], None), (None, None),
                                              (["12"], None)])
def test_pan_last4(masked, expected):
    assert pan_last4(masked) == expected
