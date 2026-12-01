"""
Ендпойнти імпорту виписок: POST /import/statement/preview і /confirm.

Застосунок з роутерами /auth і /import; підмінено лише get_db (сесія тестової
БД з відкатом), користувачі й токени — через реєстрацію. Глобальна
categorize_all_transactions (відкриває власну сесію і обробляє транзакції всіх
користувачів) замінена порожньою функцією; ці тести перевіряють збереження
сум, а не категорії.

Перевіряється: preview повертає import_id і мапінг, 422 для файлу без рядка
заголовків, порожні клітинки в preview_rows — null; confirm — 404 для
застарілого перегляду, 403 для чужого імпорту, 422 без колонки дати, без
колонки суми, без банку і для неіснуючої колонки в ручному мапінгу; суми й
знаки транзакцій з окремих колонок видатку й надходження; рядки без дати, з
нерозібраною датою, без суми і з нерозібраною сумою пропускаються з
лічильниками причин у skipped_reasons, решта рядків імпортується; порожня
клітинка опису (NaN з CSV, None з PDF) зберігається як NULL. Файл із
заголовками «дебет»/«кредит» (debit/credit) відхиляється з 422 і на preview, і
на confirm; заголовки, де ці слова — частина іншого слова, не відхиляються.
Тест з xfail фіксує, як автоматичний мапінг визначає колонку «опис».
"""
import uuid

import httpx
import pandas as pd
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select

import app.api.auth as auth_module
import app.api.imports as imports_module
from app.api.deps import get_db
from app.models.transaction import Transaction

PASSWORD = "липа-над-ставом-9"

SIGNED_CSV = (
    "дата,опис,сума,баланс\n"
    "01.03.2026,Кав'ярня Лісова,-75.50,1924.50\n"
    "02.03.2026,Повернення боргу від Остапа,1200.00,3124.50\n"
    "03.03.2026,Супермаркет Зерно,-1243.99,1880.51\n"
)
# Колонки видатку й надходження; автоматичний мапінг визначає «видаток» як
# amount_expense, а «поповнення» — як balance, тож надходження задається вручну.
SPLIT_CSV = (
    "дата,деталі операції,видаток,поповнення\n"
    "01.03.2026,Кав'ярня Лісова,75.50,\n"
    "02.03.2026,Повернення боргу від Остапа,,1200.00\n"
    "03.03.2026,Супермаркет Зерно,1243.99,\n"
)
EMPTY_AMOUNT_CSV = (
    "дата,деталі операції,сума,баланс\n"
    "01.03.2026,Кав'ярня Лісова,-75.50,1924.50\n"
    "02.03.2026,Скасована операція,,1924.50\n"
    "03.03.2026,Супермаркет Зерно,-1243.99,680.51\n"
)
# Нормальні рядки разом із порожньою датою, нерозібраною датою, порожньою сумою
# і нерозібраною сумою.
MIXED_CSV = (
    "дата,деталі операції,сума,баланс\n"
    "01.03.2026,Кав'ярня Лісова,-75.50,1924.50\n"
    ",Рядок без дати,-10.00,1914.50\n"
    "02.03.2026,Повернення боргу від Остапа,1200.00,3114.50\n"
    "31.02.2026,Неіснуюча дата,-20.00,3094.50\n"
    "03.03.2026,Супермаркет Зерно,-1243.99,1850.51\n"
    "04.03.2026,Скасована операція,,1850.51\n"
    "05.03.2026,Аптека Ромашка,-312.40,1538.11\n"
    "06.03.2026,Сума текстом,н/д,1538.11\n"
    "07.03.2026,Книгарня Сторінка,-450.00,1088.11\n"
    "08.03.2026,Кешбек,15.25,1103.36\n"
)
# Колонки видатку й надходження з рядком без жодної суми.
SPLIT_WITH_EMPTY_ROW_CSV = SPLIT_CSV + "04.03.2026,Порожній рядок,,\n"
EMPTY_DESCRIPTION_CSV = (
    "дата,деталі операції,сума,баланс\n"
    "01.03.2026,Кав'ярня Лісова,-75.50,1924.50\n"
    "02.03.2026,,-40.00,1884.50\n"
)
DEBIT_CREDIT_UNSUPPORTED = (
    "Виписки з колонками «Дебет» і «Кредит» не підтримуються: суми з них імпортувалися б "
    "з неправильним знаком. Збережи виписку з однією колонкою суми (витрати зі знаком мінус) "
    "або з окремими колонками видатку й надходження і перевір мапінг колонок на кроці перегляду."
)
DEBIT_CREDIT_HEADERS = [
    "дата,опис,Дебет,Кредит",
    "дата,опис,дебет,кредит",
    "Date,Description,DEBIT,Credit",
    "дата,деталі операції,сума (дебет),сума (кредит)",
]
DEBIT_CREDIT_ROWS = (
    "01.03.2026,Кав'ярня Лісова,75.50,\n"
    "02.03.2026,Повернення боргу від Остапа,,1200.00\n"
    "03.03.2026,Супермаркет Зерно,1243.99,\n"
)
NO_REASONS = {"no_date": 0, "bad_date": 0, "no_amount": 0, "bad_amount": 0}
NO_DATE_CSV = "опис,сума,баланс\nКав'ярня Лісова,-75.50,1924.50\nКнигарня Сторінка,-120.00,1804.50\n"
NO_AMOUNT_CSV = "дата,опис,баланс\n01.03.2026,Кав'ярня Лісова,1924.50\n02.03.2026,Книгарня Сторінка,1804.50\n"


@pytest.fixture(autouse=True)
def _skip_global_categorization(monkeypatch):
    async def _noop():
        return {}

    monkeypatch.setattr(imports_module, "categorize_all_transactions", _noop)


@pytest_asyncio.fixture
async def client(db_session):
    app = FastAPI()
    app.include_router(auth_module.router)
    app.include_router(imports_module.router)

    async def _db():
        yield db_session

    app.dependency_overrides[get_db] = _db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def _token(client, email: str) -> dict:
    resp = await client.post("/auth/register", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _preview(client, auth: dict, csv_text: str, filename: str = "vypyska.csv"):
    return await client.post("/import/statement/preview", headers=auth,
                             files={"file": (filename, csv_text.encode("utf-8"), "text/csv")})


async def _import_id(client, auth: dict, csv_text: str) -> str:
    resp = await _preview(client, auth, csv_text)
    assert resp.status_code == 200, resp.text
    return resp.json()["import_id"]


async def _cached_import(client, auth: dict, csv_text: str, filename: str = "vypyska.csv") -> str:
    """Кладе файл у кеш перегляду від імені власника токена і повертає import_id."""
    user_id = (await client.get("/auth/me", headers=auth)).json()["id"]
    import_id = str(uuid.uuid4())
    imports_module._pending_imports[import_id] = {
        "user_id": user_id, "file_bytes": csv_text.encode("utf-8"), "filename": filename,
    }
    return import_id


async def _descriptions(db_session, account_id: str) -> list:
    rows = (await db_session.execute(
        select(Transaction.description).where(Transaction.account_id == account_id).order_by(Transaction.time)
    )).scalars().all()
    return list(rows)


async def _amounts_by_description(db_session, account_id: str) -> dict[str, int]:
    rows = (await db_session.execute(
        select(Transaction.description, Transaction.amount).where(Transaction.account_id == account_id)
    )).all()
    return {description: amount for description, amount in rows}


async def test_preview_returns_import_id_and_mapping(client):
    auth = await _token(client, "oksana.verba@example.com")

    resp = await _preview(client, auth, SIGNED_CSV)

    assert resp.status_code == 200
    body = resp.json()
    assert body["import_id"] in imports_module._pending_imports
    assert body["mapping"]["date"] == "дата"
    assert body["mapping"]["amount_signed"] == "сума"
    assert len(body["preview_rows"]) == 3


async def test_preview_unparseable_file_is_422(client):
    auth = await _token(client, "pavlo.grab@example.com")

    resp = await _preview(client, auth, "a,b\n1,2\n", filename="dyvnyi.csv")

    assert resp.status_code == 422
    assert resp.json()["detail"].startswith("Не вдалося знайти рядок заголовків")


async def test_confirm_unknown_import_is_404(client):
    auth = await _token(client, "yurii.kalyna@example.com")

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": "no-such-import", "bank_id": "privatbank"})

    assert resp.status_code == 404
    assert resp.json()["detail"] == (
        "Попередній перегляд файлу не знайдено або він застарів. Завантаж файл ще раз."
    )


async def test_confirm_import_of_another_user_is_403(client, db_session):
    owner = await _token(client, "khrystyna.lypa@example.com")
    stranger = await _token(client, "denys.osyka@example.com")
    import_id = await _import_id(client, owner, SIGNED_CSV)

    resp = await client.post("/import/statement/confirm", headers=stranger,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 403
    assert resp.json()["detail"] == "Цей імпорт належить іншому користувачу."
    assert import_id in imports_module._pending_imports
    assert (await db_session.execute(select(Transaction.id))).first() is None


@pytest.mark.parametrize("csv_text, detail", [
    (NO_DATE_CSV, "Колонку дати не визначено — імпорт неможливий"),
    (NO_AMOUNT_CSV, "Колонку суми не визначено (ні єдину, ні пару дебет/кредит) — імпорт неможливий"),
])
async def test_confirm_without_date_or_amount_column_is_422(client, db_session, csv_text, detail):
    auth = await _token(client, "vira.kashtan@example.com")
    import_id = await _import_id(client, auth, csv_text)

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 422
    assert resp.json()["detail"] == detail
    assert (await db_session.execute(select(Transaction.id))).first() is None


async def test_confirm_without_bank_is_422(client, db_session):
    auth = await _token(client, "roman.yalyna@example.com")
    import_id = await _import_id(client, auth, SIGNED_CSV)

    resp = await client.post("/import/statement/confirm", headers=auth, json={"import_id": import_id})

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Вибери банк зі списку або вкажи назву свого банку."
    assert (await db_session.execute(select(Transaction.id))).first() is None


async def test_confirm_with_unknown_override_column_is_422(client):
    auth = await _token(client, "liudmyla.tern@example.com")
    import_id = await _import_id(client, auth, SIGNED_CSV)

    resp = await client.post("/import/statement/confirm", headers=auth, json={
        "import_id": import_id, "bank_id": "privatbank",
        "mapping_override": {"description": "Такої колонки немає"},
    })

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Колонка 'Такої колонки немає' для поля 'description' не знайдена у файлі"


async def test_confirm_split_columns_store_expense_negative_and_income_positive(client, db_session):
    auth = await _token(client, "stepan.horikh@example.com")
    preview = await _preview(client, auth, SPLIT_WITH_EMPTY_ROW_CSV)
    assert preview.status_code == 200, preview.text
    assert "amount_signed" not in preview.json()["mapping"]

    resp = await client.post("/import/statement/confirm", headers=auth, json={
        "import_id": preview.json()["import_id"], "bank_id": "privatbank",
        "mapping_override": {"amount_expense": "видаток", "amount_income": "поповнення"},
    })

    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 3
    assert resp.json()["skipped"] == 1
    assert resp.json()["skipped_reasons"] == {**NO_REASONS, "no_amount": 1}
    assert await _amounts_by_description(db_session, resp.json()["account_id"]) == {
        "Кав'ярня Лісова": -7_550,
        "Повернення боргу від Остапа": 120_000,
        "Супермаркет Зерно": -124_399,
    }


async def test_preview_file_with_empty_cells_is_200_with_nulls(client):
    auth = await _token(client, "mariia.chebrets@example.com")

    resp = await _preview(client, auth, SPLIT_CSV)

    assert resp.status_code == 200, resp.text
    rows = resp.json()["preview_rows"]
    assert rows[0] == {"дата": "01.03.2026", "деталі операції": "Кав'ярня Лісова",
                       "видаток": "75.50", "поповнення": None}
    assert rows[1] == {"дата": "02.03.2026", "деталі операції": "Повернення боргу від Остапа",
                       "видаток": None, "поповнення": "1200.00"}


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="map_columns визначає колонку «опис» як category, а не description")
async def test_preview_maps_opys_header_to_description(client):
    auth = await _token(client, "zoriana.mak@example.com")

    resp = await _preview(client, auth, SIGNED_CSV)

    assert resp.json()["mapping"].get("description") == "опис"


@pytest.mark.parametrize("header", DEBIT_CREDIT_HEADERS)
async def test_preview_debit_credit_headers_is_422(client, header):
    auth = await _token(client, "ostap.vilkha@example.com")
    pending_before = set(imports_module._pending_imports)

    resp = await _preview(client, auth, f"{header}\n{DEBIT_CREDIT_ROWS}")

    assert resp.status_code == 422
    assert resp.json()["detail"] == DEBIT_CREDIT_UNSUPPORTED
    assert set(imports_module._pending_imports) == pending_before


@pytest.mark.parametrize("header", DEBIT_CREDIT_HEADERS)
async def test_confirm_debit_credit_headers_is_422_and_imports_nothing(client, db_session, header):
    auth = await _token(client, "ostap.vilkha@example.com")
    import_id = await _cached_import(client, auth, f"{header}\n{DEBIT_CREDIT_ROWS}")

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 422
    assert resp.json()["detail"] == DEBIT_CREDIT_UNSUPPORTED
    assert (await db_session.execute(select(Transaction.id))).first() is None


async def test_header_with_kredyt_inside_another_word_is_not_rejected(client, db_session):
    auth = await _token(client, "olha.kruk@example.com")
    csv_text = (
        "дата,деталі операції,сума,баланс,кредитна картка\n"
        "01.03.2026,Кав'ярня Лісова,-75.50,1924.50,5168 **** 1234\n"
        "02.03.2026,Супермаркет Зерно,-1243.99,680.51,5168 **** 1234\n"
    )
    import_id = await _import_id(client, auth, csv_text)

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 200, resp.text
    assert await _amounts_by_description(db_session, resp.json()["account_id"]) == {
        "Кав'ярня Лісова": -7_550,
        "Супермаркет Зерно": -124_399,
    }


async def test_confirm_skips_row_with_empty_amount(client, db_session):
    auth = await _token(client, "nadiia.hlid@example.com")
    import_id = await _import_id(client, auth, EMPTY_AMOUNT_CSV)

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 2
    assert resp.json()["skipped"] == 1
    assert resp.json()["skipped_reasons"] == {**NO_REASONS, "no_amount": 1}
    assert await _amounts_by_description(db_session, resp.json()["account_id"]) == {
        "Кав'ярня Лісова": -7_550,
        "Супермаркет Зерно": -124_399,
    }


async def test_confirm_mixed_file_imports_valid_rows_and_counts_skipped(client, db_session):
    auth = await _token(client, "vasyl.smereka@example.com")
    import_id = await _import_id(client, auth, MIXED_CSV)

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 6
    assert resp.json()["skipped"] == 4
    assert resp.json()["skipped_reasons"] == {"no_date": 1, "bad_date": 1, "no_amount": 1, "bad_amount": 1}
    assert await _amounts_by_description(db_session, resp.json()["account_id"]) == {
        "Кав'ярня Лісова": -7_550,
        "Повернення боргу від Остапа": 120_000,
        "Супермаркет Зерно": -124_399,
        "Аптека Ромашка": -31_240,
        "Книгарня Сторінка": -45_000,
        "Кешбек": 1_525,
    }


async def test_confirm_empty_description_cell_is_stored_as_null(client, db_session):
    auth = await _token(client, "yaryna.bilous@example.com")
    import_id = await _import_id(client, auth, EMPTY_DESCRIPTION_CSV)

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 2
    assert await _descriptions(db_session, resp.json()["account_id"]) == ["Кав'ярня Лісова", None]


async def test_confirm_empty_description_cell_from_pdf_reader_is_stored_as_null(client, db_session, monkeypatch):
    """PDF-читач повертає DataFrame з None у порожніх клітинках; читача підмінено таким DataFrame."""
    rows = [["дата", "деталі операції", "сума", "баланс"],
            ["01.03.2026", "Кав'ярня Лісова", "-75.50", "1924.50"],
            ["02.03.2026", None, "-40.00", "1884.50"]]
    monkeypatch.setattr(imports_module, "read_statement_file", lambda file_bytes, filename: pd.DataFrame(rows, dtype=str))
    auth = await _token(client, "ivanna.horobets@example.com")
    import_id = await _cached_import(client, auth, "", filename="vypyska.pdf")

    resp = await client.post("/import/statement/confirm", headers=auth,
                             json={"import_id": import_id, "bank_id": "privatbank"})

    assert resp.status_code == 200, resp.text
    assert await _descriptions(db_session, resp.json()["account_id"]) == ["Кав'ярня Лісова", None]
