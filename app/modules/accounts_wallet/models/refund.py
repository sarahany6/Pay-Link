"""refunds table: customer refund requests of completed payments, decided by
a support employee.

payment_id points to payments (another module), so it is a plain string
ForeignKey; no model of that module is imported here.
"""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.accounts_wallet.models.ledger_entry import LedgerEntry
    from app.modules.accounts_wallet.models.user import User


class Refund(Base):
    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Requested','Approved','Rejected')", name="status_valid"
        ),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "(status='Requested') = "
            "(decided_at IS NULL AND decided_by_user_id IS NULL)",
            name="decision_fields_iff_decided",
        ),
        CheckConstraint(
            "credit_ledger_entry_id IS NULL OR status='Approved'",
            name="credit_entry_only_if_approved",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    payment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("payments.id")
    )
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    decided_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id")
    )
    credit_ledger_entry_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("ledger_entries.id"), unique=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(
        String(10), default="Requested", server_default=text("'Requested'")
    )
    reason: Mapped[str] = mapped_column(String(255))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    decision_reason: Mapped[str | None] = mapped_column(String(255))

    customer: Mapped["User"] = relationship(foreign_keys=[customer_id])
    decided_by: Mapped[Optional["User"]] = relationship(
        foreign_keys=[decided_by_user_id]
    )
    credit_ledger_entry: Mapped[Optional["LedgerEntry"]] = relationship()
