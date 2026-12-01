"""
Автентифікація наскрізно: реєстрація, вхід і перевірка Bearer-токена.

Застосунок з роутерами /auth і /debt; підмінено лише get_db (сесія тестової
БД з відкатом), get_current_user працює як у продукті. Перевіряються коди
відповідей і тексти помилок реєстрації й входу, відмова 401 для зіпсованого,
простроченого токена і токена неіснуючого користувача, доступ з валідним
токеном і те, що токен одного користувача не дає доступу до боргу іншого.
"""
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from jose import jwt

import app.api.auth as auth_module
import app.api.debt as debt_module
from app.api.deps import get_db
from app.core.config import ALGORITHM, SECRET_KEY
from app.core.security import create_access_token

PASSWORD = "сосна-і-вітер-42"
LOGIN_ERROR = "Невірний email або пароль"
CREDENTIALS_ERROR = "Не вдалося підтвердити користувача"
DEBT = {"name": "Розстрочка на пральну машину", "balance": 12_000, "monthly_rate": 0.015,
        "min_payment": 1_000, "debt_type": "installment"}


@pytest_asyncio.fixture
async def client(db_session):
    app = FastAPI()
    app.include_router(auth_module.router)
    app.include_router(debt_module.router)

    async def _db():
        yield db_session

    app.dependency_overrides[get_db] = _db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def _register(client, email: str, password: str = PASSWORD) -> str:
    resp = await client.post("/auth/register", json={"email": email, "password": password})
    assert resp.status_code == 201, resp.text
    return resp.json()["access_token"]


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def test_register_returns_token_for_this_user(client):
    token = await _register(client, "orysia.kvitka@example.com")

    me = await client.get("/auth/me", headers=_bearer(token))
    assert me.status_code == 200
    assert me.json()["email"] == "orysia.kvitka@example.com"


async def test_register_taken_email_is_400(client):
    await _register(client, "taras.lis@example.com")

    resp = await client.post("/auth/register", json={"email": "taras.lis@example.com", "password": "інший-пароль-77"})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Користувач з таким email вже існує"


async def test_register_short_password_is_400(client):
    resp = await client.post("/auth/register", json={"email": "marta.hai@example.com", "password": "1234567"})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Пароль має містити щонайменше 8 символів"

    login = await client.post("/auth/login", json={"email": "marta.hai@example.com", "password": "1234567"})
    assert login.status_code == 401, "користувача з коротким паролем не мало бути створено"


async def test_login_returns_working_token(client):
    await _register(client, "bohdan.yar@example.com")

    resp = await client.post("/auth/login", json={"email": "bohdan.yar@example.com", "password": PASSWORD})
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    me = await client.get("/auth/me", headers=_bearer(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["email"] == "bohdan.yar@example.com"


async def test_login_unknown_email_and_wrong_password_give_identical_401(client):
    await _register(client, "iryna.dub@example.com")

    unknown = await client.post("/auth/login", json={"email": "nobody.here@example.com", "password": PASSWORD})
    wrong = await client.post("/auth/login", json={"email": "iryna.dub@example.com", "password": "не-той-пароль-1"})

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json() == {"detail": LOGIN_ERROR}


@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="HTTPBearer у FastAPI 0.115 відповідає 403 «Not authenticated», коли заголовка Authorization немає",
)
async def test_protected_endpoint_without_token_is_401(client):
    resp = await client.get("/auth/me")
    assert resp.status_code == 401


async def test_protected_endpoint_with_corrupted_token_is_401(client):
    token = await _register(client, "nazar.bereza@example.com")
    header, payload, signature = token.split(".")
    corrupted = ".".join([header, payload, signature[:-2] + ("AA" if signature[-2:] != "AA" else "BB")])

    resp = await client.get("/auth/me", headers=_bearer(corrupted))
    assert resp.status_code == 401
    assert resp.json()["detail"] == CREDENTIALS_ERROR


async def test_protected_endpoint_with_expired_token_is_401(client):
    token = await _register(client, "solomiia.vyshnia@example.com")
    user_id = (await client.get("/auth/me", headers=_bearer(token))).json()["id"]
    expired = jwt.encode({"sub": user_id, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
                         SECRET_KEY, algorithm=ALGORITHM)

    resp = await client.get("/auth/me", headers=_bearer(expired))
    assert resp.status_code == 401
    assert resp.json()["detail"] == CREDENTIALS_ERROR


async def test_valid_token_of_missing_user_is_401(client):
    resp = await client.get("/auth/me", headers=_bearer(create_access_token("no-such-user")))
    assert resp.status_code == 401
    assert resp.json()["detail"] == CREDENTIALS_ERROR


async def test_token_of_one_user_gives_no_access_to_debt_of_another(client):
    token_a = await _register(client, "andrii.klen@example.com")
    token_b = await _register(client, "halyna.yavir@example.com")
    created = await client.post("/debt", json=DEBT, headers=_bearer(token_b))
    assert created.status_code == 201, created.text
    debt_id = created.json()["id"]

    own = await client.get("/debt", headers=_bearer(token_b))
    assert [d["id"] for d in own.json()] == [debt_id]

    foreign_list = await client.get("/debt", headers=_bearer(token_a))
    assert foreign_list.status_code == 200
    assert foreign_list.json() == []

    foreign_patch = await client.patch(f"/debt/{debt_id}", json={"name": "Чужа зміна"}, headers=_bearer(token_a))
    assert foreign_patch.status_code == 404
    assert foreign_patch.json()["detail"] == "Борг не знайдено"

    still = await client.get("/debt", headers=_bearer(token_b))
    assert still.json()[0]["name"] == DEBT["name"]
