"""user step state

Таблиця user_step_state: явні рішення користувача щодо кроків головного екрана.

Revision ID: 04277902b407
Revises: 0d70b6face22
Create Date: 2026-11-20 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "04277902b407"
down_revision: Union[str, Sequence[str], None] = "0d70b6face22"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Створює таблицю user_step_state."""
    op.create_table(
        "user_step_state",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("step_key", sa.String(length=32), primary_key=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("dismissed_until", sa.Date(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("clock_timestamp()")),
        sa.CheckConstraint("status IN ('skipped', 'declared_none', 'seen', 'dismissed')",
                           name="ck_user_step_state_status"),
        sa.CheckConstraint("status <> 'dismissed' OR dismissed_until IS NOT NULL",
                           name="ck_user_step_state_dismissed_until"),
    )


def downgrade() -> None:
    """Видаляє таблицю user_step_state."""
    op.drop_table("user_step_state")
