"""
Конфігурація Alembic: URL бази з .env і метадані всіх моделей застосунку.
"""
import os
from logging.config import fileConfig
 
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool
 
from alembic import context
 
# --- Підключення .env, щоб Alembic бачив DATABASE_URL ---
load_dotenv()
 
# --- Підключення Base і ВСІХ моделей проєкту ---
# Без цих імпортів SQLAlchemy не побачить таблиці в Base.metadata,
# і --autogenerate згенерує ПОРОЖНЮ міграцію.
from app.models.database import Base
from app.models.user import User
from app.models.account import Account
from app.models.bank import Bank
from app.models.transaction import Transaction
from app.models.debt import Debt
from app.models.debt_plan import DebtBalanceCheck, DebtPayment, DebtPlanMonth, DebtPlanSchedule, DebtPlanVersion
from app.models.loan import Loan
from app.models.asset import Asset
from app.models.forecast import Forecast
from app.models.milp_plan import MilpPlan
from app.models.sync_job import SyncJob
from app.models.category_training_example import CategoryTrainingExample
from app.models.user_category import UserCategory
from app.models.user_step_state import UserStepState
 
config = context.config
 
# Синхронний URL (psycopg2), НЕ +asyncpg — Alembic не async.
db_url = os.getenv("DATABASE_URL")
if not db_url:
    raise RuntimeError("DATABASE_URL не знайдено в .env")
config.set_main_option("sqlalchemy.url", db_url)
 
# Передане ззовні з'єднання (config.attributes["connection"]) означає виклик
# з коду: логування застосунку тоді не переналаштовується.
if config.config_file_name is not None and config.attributes.get("connection") is None:
    fileConfig(config.config_file_name)
 
target_metadata = Base.metadata
 
 
def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()
 
 
def run_migrations_online() -> None:
    external = config.attributes.get("connection")
    if external is not None:
        context.configure(connection=external, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
 
 
if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
