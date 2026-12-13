"""payments table: one bill payment and its current life-cycle state.

There is no total column: total = bill_amount + fee.
customer_id and agent_id point to users, biller_service_id to biller_services
and rejected_by_fraud_rule_id to fraud_rules (other modules), so they are plain
string ForeignKeys; no model of those modules is imported here.
"""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.payment_processing.models.payment_state_change import (
        PaymentStateChange,
    )


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint(
            "customer_id",
            "idempotency_key",
            name="uq_payments_customer_id_idempotency_key",
        ),
        CheckConstraint(
            "state IN ('Initiated','FundsHeld','SentToBiller','Completed',"
            "'Failed','Unknown','Rejected','Refunded')",
            name="state_valid",
        ),
        CheckConstraint(
            "bill_amount > 0 AND fee >= 0 AND requery_count >= 0",
            name="amounts_and_requery_valid",
        ),
        CheckConstraint(
            "rejected_by_fraud_rule_id IS NULL OR state = 'Rejected'",
            name="fraud_rule_only_if_rejected",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(100))
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    agent_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    biller_service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biller_services.id")
    )
    rejected_by_fraud_rule_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("fraud_rules.id")
    )
    customer_inputs: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    bill_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    fee: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    state: Mapped[str] = mapped_column(String(15))
    status_reason: Mapped[str | None] = mapped_column(String(255))
    biller_reference: Mapped[str | None] = mapped_column(String(100))
    requery_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0")
    )
    next_requery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    state_changes: Mapped[list["PaymentStateChange"]] = relationship(
        back_populates="payment", passive_deletes=True
    )
