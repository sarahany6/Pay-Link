"""payment_state_changes table: history of every state a payment went through."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.payment_processing.models.payment import Payment


class PaymentStateChange(Base):
    __tablename__ = "payment_state_changes"
    __table_args__ = (
        CheckConstraint(
            "from_state IS NULL OR from_state IN ('Initiated','FundsHeld',"
            "'SentToBiller','Completed','Failed','Unknown','Rejected','Refunded')",
            name="from_state_valid",
        ),
        CheckConstraint(
            "to_state IN ('Initiated','FundsHeld','SentToBiller','Completed',"
            "'Failed','Unknown','Rejected','Refunded')",
            name="to_state_valid",
        ),
        CheckConstraint(
            "from_state IS NULL OR from_state <> to_state",
            name="state_actually_changes",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    payment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("payments.id", ondelete="CASCADE")
    )
    from_state: Mapped[str | None] = mapped_column(String(15))
    to_state: Mapped[str] = mapped_column(String(15))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trigger_source: Mapped[str] = mapped_column(String(60))
    reason: Mapped[str | None] = mapped_column(String(255))

    payment: Mapped["Payment"] = relationship(back_populates="state_changes")
