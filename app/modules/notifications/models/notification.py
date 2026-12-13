"""notifications table: one message to a customer on one channel, with its
delivery status and number of attempts.

customer_id and payment_id point to users and payments (other modules), so
they are plain string ForeignKeys; no model of those modules is imported here.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.database.base import Base


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint("channel IN ('SMS','Push','Email')", name="channel_valid"),
        CheckConstraint(
            "status IN ('Pending','Sent','Undelivered')", name="status_valid"
        ),
        CheckConstraint("attempts BETWEEN 0 AND 3", name="attempts_in_range"),
        CheckConstraint(
            "status <> 'Undelivered' OR attempts = 3",
            name="undelivered_after_3_attempts",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    payment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("payments.id")
    )
    channel: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(
        String(12), default="Pending", server_default=text("'Pending'")
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
