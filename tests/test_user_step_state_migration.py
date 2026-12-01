"""
Міграція user_step_state: downgrade до попередньої ревізії видаляє таблицю, upgrade створює її з обмеженнями.

Виконується в одній транзакції тестової БД, яка в кінці відкочується.
"""
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "0d70b6face22"


def test_upgrade_and_downgrade():
    url = make_url(os.environ["DATABASE_URL"]).set(drivername="postgresql+psycopg2")
    assert (url.database or "").endswith("_test")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            trans = conn.begin()
            try:
                conn.execute(text("SET LOCAL lock_timeout = '5s'"))
                cfg = Config(str(ROOT / "alembic.ini"))
                cfg.set_main_option("script_location", str(ROOT / "alembic"))
                cfg.attributes["connection"] = conn

                command.downgrade(cfg, PREVIOUS_REVISION)
                assert "user_step_state" not in inspect(conn).get_table_names()

                command.upgrade(cfg, "head")
                insp = inspect(conn)
                assert "user_step_state" in insp.get_table_names()
                assert insp.get_pk_constraint("user_step_state")["constrained_columns"] == ["user_id", "step_key"]

                conn.execute(text("INSERT INTO users (id, email, password_hash) VALUES ('mig-u', 'mig@example.com', 'x')"))
                conn.execute(text("INSERT INTO user_step_state (user_id, step_key, status) VALUES ('mig-u', 'import', 'skipped')"))
                assert conn.execute(text("SELECT updated_at IS NOT NULL FROM user_step_state")).scalar_one()
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.execute(text("INSERT INTO user_step_state (user_id, step_key, status) "
                                          "VALUES ('mig-u', 'capacity', 'dismissed')"))
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.execute(text("INSERT INTO user_step_state (user_id, step_key, status) "
                                          "VALUES ('mig-u', 'assets', 'done')"))
            finally:
                trans.rollback()
    finally:
        engine.dispose()
