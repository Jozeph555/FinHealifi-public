"""
Модель явних рішень користувача щодо кроків головного екрана.
"""
from sqlalchemy import CheckConstraint, Column, Date, DateTime, ForeignKey, String
from sqlalchemy.sql import func

from app.models.database import Base


class UserStepState(Base):
    """Рішення користувача щодо кроку: skipped, declared_none, seen або dismissed.

    Виконання кроку за даними (є транзакції, борги, план) тут не зберігається.
    dismissed_until — до якої дати (виключно) крок прихований; обов'язкове для
    dismissed.
    """
    __tablename__ = "user_step_state"
    __table_args__ = (
        CheckConstraint("status IN ('skipped', 'declared_none', 'seen', 'dismissed')",
                        name="ck_user_step_state_status"),
        CheckConstraint("status <> 'dismissed' OR dismissed_until IS NOT NULL",
                        name="ck_user_step_state_dismissed_until"),
    )

    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    step_key = Column(String(32), primary_key=True)
    status = Column(String, nullable=False)
    dismissed_until = Column(Date, nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp())
