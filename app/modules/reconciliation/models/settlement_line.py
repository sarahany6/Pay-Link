"""settlement_lines table: one payment listed in a settlement file.

payment_reference is NOT a foreign key: the file may list payments PayLink
does not have.
"""

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Numeric,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.reconciliation.models.settlement_file import SettlementFile


class SettlementLine(Base):
    __tablename__ = "settlement_lines"
    __table_args__ = (CheckConstraint("amount >= 0", name="amount_not_negative"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    settlement_file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("settlement_files.id")
    )
    payment_reference: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(String(30))

    settlement_file: Mapped["SettlementFile"] = relationship(back_populates="lines")
