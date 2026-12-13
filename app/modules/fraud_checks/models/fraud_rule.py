"""fraud_rules table: configurable rules used by the fraud-check chain."""

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Identity,
    Integer,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.database.base import Base


class FraudRule(Base):
    __tablename__ = "fraud_rules"
    __table_args__ = (
        CheckConstraint(
            "rule_type IN ('DailyLimit','VelocityLimit','BlockedAccount',"
            "'SingleAmountLimit')",
            name="rule_type_valid",
        ),
        CheckConstraint(
            "rule_type <> 'VelocityLimit' OR ("
            "max_payments IS NOT NULL AND max_payments > 0 "
            "AND window_seconds IS NOT NULL AND window_seconds > 0 "
            "AND block_minutes IS NOT NULL AND block_minutes > 0)",
            name="velocity_fields_required",
        ),
        CheckConstraint(
            "rule_type <> 'SingleAmountLimit' OR ("
            "min_amount IS NOT NULL AND max_amount IS NOT NULL "
            "AND max_amount >= min_amount)",
            name="single_amount_fields_required",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    rule_type: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    max_payments: Mapped[int | None] = mapped_column(Integer)
    window_seconds: Mapped[int | None] = mapped_column(Integer)
    block_minutes: Mapped[int | None] = mapped_column(Integer)
    min_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
