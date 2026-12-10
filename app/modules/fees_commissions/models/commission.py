"""commissions table: the agent's commission for one completed payment.

payment_id, agent_id and ledger_entry_id point to tables of other modules
(payments, users, ledger_entries), so they are plain string ForeignKeys; no
model of those modules is imported here.

commissions.ledger_entry_id points to the agent's credit row of the
commission (the other row is the system account's debit).
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.database.base import Base


class Commission(Base):
    __tablename__ = "commissions"
    __table_args__ = (
        CheckConstraint(
            "rate BETWEEN 0 AND 100 AND amount >= 0", name="rate_and_amount_valid"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    payment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("payments.id"), unique=True
    )
    agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    ledger_entry_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("ledger_entries.id"), unique=True
    )
    rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    credited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
