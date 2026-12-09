"""ledger_entries table: the append-only record of every money movement.

Balance = SUM(amount) per wallet and bucket. Amounts are signed.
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
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.accounts_wallet.models.audit_record import AuditRecord
    from app.modules.accounts_wallet.models.system_account import SystemAccount
    from app.modules.accounts_wallet.models.user import User
    from app.modules.accounts_wallet.models.wallet import Wallet


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (
        # A top-up request carries a key; the same key cannot be applied twice
        # to one wallet. NULL keys (all non-top-up rows) never collide.
        UniqueConstraint(
            "wallet_id",
            "idempotency_key",
            name="uq_ledger_entries_wallet_id_idempotency_key",
        ),
        CheckConstraint(
            "(wallet_id IS NOT NULL)::int + (system_account_id IS NOT NULL)::int = 1",
            name="exactly_one_account",
        ),
        CheckConstraint(
            "entry_type IN ('TopUp','Hold','Release','Charge','FeeIncome',"
            "'Commission','RefundCredit')",
            name="entry_type_valid",
        ),
        CheckConstraint("bucket IN ('Available','Held')", name="bucket_valid"),
        CheckConstraint("amount <> 0", name="amount_not_zero"),
        CheckConstraint(
            "system_account_id IS NULL OR bucket = 'Available'",
            name="system_account_available_only",
        ),
        CheckConstraint(
            "top_up_method IS NULL OR top_up_method IN ('SimulatedCard','AgentCash')",
            name="top_up_method_valid",
        ),
        CheckConstraint(
            "(top_up_method IS NOT NULL) = (entry_type = 'TopUp')",
            name="top_up_method_iff_topup",
        ),
        CheckConstraint(
            "COALESCE(top_up_method = 'AgentCash', false) = (agent_id IS NOT NULL)",
            name="agent_iff_agent_cash",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    wallet_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("wallets.id")
    )
    system_account_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("system_accounts.id")
    )
    agent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id")
    )
    payment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("payments.id")
    )
    audit_record_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("audit_records.id")
    )
    entry_type: Mapped[str] = mapped_column(String(20))
    bucket: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    top_up_method: Mapped[str | None] = mapped_column(String(20))
    idempotency_key: Mapped[str | None] = mapped_column(String(100))

    wallet: Mapped[Optional["Wallet"]] = relationship(
        back_populates="ledger_entries"
    )
    system_account: Mapped[Optional["SystemAccount"]] = relationship(
        back_populates="ledger_entries"
    )
    agent: Mapped[Optional["User"]] = relationship(foreign_keys=[agent_id])
    audit_record: Mapped["AuditRecord"] = relationship()
