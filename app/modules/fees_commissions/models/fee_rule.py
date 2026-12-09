"""fee_rules table: how the service fee is calculated (fixed, percentage or
tiered), with an optional promotion period."""

from datetime import date
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, Date, Identity, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.database.base import Base


class FeeRule(Base):
    __tablename__ = "fee_rules"
    __table_args__ = (
        CheckConstraint(
            "fee_type IN ('Fixed','Percentage','Tiered')", name="fee_type_valid"
        ),
        CheckConstraint(
            "fee_type <> 'Fixed' OR fixed_amount IS NOT NULL",
            name="fixed_needs_fixed_amount",
        ),
        CheckConstraint(
            "fee_type <> 'Percentage' OR percentage IS NOT NULL",
            name="percentage_needs_percentage",
        ),
        CheckConstraint(
            "fee_type <> 'Tiered' OR (tier_threshold IS NOT NULL "
            "AND low_tier_fee IS NOT NULL AND high_tier_fee IS NOT NULL)",
            name="tiered_needs_tier_fields",
        ),
        CheckConstraint(
            "fixed_amount >= 0 AND percentage >= 0 AND minimum_fee >= 0 "
            "AND tier_threshold >= 0 AND low_tier_fee >= 0 AND high_tier_fee >= 0",
            name="values_not_negative",
        ),
        CheckConstraint(
            "(promotion_start IS NULL) = (promotion_end IS NULL)",
            name="promotion_dates_together",
        ),
        CheckConstraint(
            "promotion_end >= promotion_start", name="promotion_end_after_start"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    fee_type: Mapped[str] = mapped_column(String(12))
    fixed_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    percentage: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    minimum_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    tier_threshold: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    low_tier_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    high_tier_fee: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    promotion_start: Mapped[date | None] = mapped_column(Date)
    promotion_end: Mapped[date | None] = mapped_column(Date)
