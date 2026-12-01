"""
SQL-echo рушія БД: вмикається лише SQL_ECHO=1, за замовчуванням вимкнений.

З увімкненим echo SQLAlchemy пише в лог кожен запит разом із параметрами
(email, ідентифікатори користувачів, суми й описи транзакцій).
"""
import pytest

import app.models.database as database
from app.models.database import read_sql_echo


def test_echo_off_without_env():
    assert read_sql_echo({}) is False
    assert read_sql_echo({"SQL_ECHO": ""}) is False


@pytest.mark.parametrize("raw", ["0", "true", "yes", "on", " 1x", "2"])
def test_echo_off_for_any_value_but_one(raw):
    assert read_sql_echo({"SQL_ECHO": raw}) is False


@pytest.mark.parametrize("raw", ["1", " 1 "])
def test_echo_on_only_for_one(raw):
    assert read_sql_echo({"SQL_ECHO": raw}) is True


def test_engine_echo_follows_env():
    assert database.engine.echo is read_sql_echo()


def test_engine_echo_off_by_default(monkeypatch):
    monkeypatch.delenv("SQL_ECHO", raising=False)
    assert read_sql_echo() is False
