"""settlement_files table: a biller's daily list of payments it received.

biller_id points to billers (Biller Catalog module), so it is a plain string
ForeignKey; no model of that module is imported here.
"""

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.reconciliation.models.reconciliation_report import (
        ReconciliationReport,
    )
    from app.modules.reconciliation.models.settlement_line import SettlementLine


class SettlementFile(Base):
    __tablename__ = "settlement_files"
    __table_args__ = (
        UniqueConstraint(
            "biller_id", "file_name", name="uq_settlement_files_biller_id_file_name"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    biller_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("billers.id"))
    file_name: Mapped[str] = mapped_column(String(150))
    business_date: Mapped[date] = mapped_column(Date)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list["SettlementLine"]] = relationship(
        back_populates="settlement_file"
    )
    report: Mapped["ReconciliationReport | None"] = relationship(
        back_populates="settlement_file", uselist=False
    )
