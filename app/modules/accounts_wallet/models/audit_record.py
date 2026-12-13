"""audit_records table: who did what, when and why, for every money movement
and admin action.

payment_id points to payments (another module), so it is a plain string
ForeignKey; no model of that module is imported here.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Optional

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
    from app.modules.accounts_wallet.models.user import User


class AuditRecord(Base):
    __tablename__ = "audit_records"
    __table_args__ = (
        CheckConstraint(
            "length(trim(who)) > 0 AND length(trim(why)) > 0",
            name="who_why_not_blank",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    action: Mapped[str] = mapped_column(String(100))
    who: Mapped[str] = mapped_column(String(100))
    why: Mapped[str] = mapped_column(String(255))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # NULL for system actors (Scheduler, callbacks, retries)
    performed_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id")
    )
    # NULL for admin actions
    payment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("payments.id")
    )

    performed_by: Mapped[Optional["User"]] = relationship(
        foreign_keys=[performed_by_user_id]
    )
