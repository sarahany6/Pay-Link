"""biller_services table: the services a biller offers (e.g. electricity bill),
with amount limits and the input fields the customer must provide.

fee_rule_id points to fee_rules (Fees and Commissions module), so it is a plain
string ForeignKey; no model of that module is imported here.
"""

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.biller_catalog.models.biller import Biller


class BillerService(Base):
    __tablename__ = "biller_services"
    __table_args__ = (
        UniqueConstraint("biller_id", "name", name="uq_biller_services_biller_id_name"),
        CheckConstraint(
            "min_amount >= 0 AND max_amount >= min_amount",
            name="amount_range_valid",
        ),
        CheckConstraint(
            "jsonb_typeof(required_fields) = 'array'",
            name="required_fields_is_array",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    biller_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("billers.id"))
    fee_rule_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fee_rules.id"))
    name: Mapped[str] = mapped_column(String(60))
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    min_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    max_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    required_fields: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )

    biller: Mapped["Biller"] = relationship(back_populates="services")
