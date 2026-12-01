"""
Підключення до БД: async-рушій SQLAlchemy і фабрика сесій.
"""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import DeclarativeBase, sessionmaker
import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL").replace(
    "postgresql://", "postgresql+asyncpg://"
)

SQL_ECHO_ENV = "SQL_ECHO"


def read_sql_echo(env=None) -> bool:
    """Повертає True лише для SQL_ECHO=1: тоді SQLAlchemy пише в лог кожен запит разом із параметрами.

    Args:
        env: Словник змінних середовища; за замовчуванням os.environ.
    """
    return ((env if env is not None else os.environ).get(SQL_ECHO_ENV) or "").strip() == "1"


engine = create_async_engine(DATABASE_URL, echo=read_sql_echo())
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

class Base(DeclarativeBase):
    """Базовий клас ORM-моделей."""
    pass
