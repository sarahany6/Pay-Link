"""reconciliation_reports table: one report per reconciled settlement file."""

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Identity
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.reconciliation.models.reconciliation_difference import (
        ReconciliationDifference,
    )
    from app.modules.reconciliation.models.settlement_file import SettlementFile


class ReconciliationReport(Base):
    __tablename__ = "reconciliation_reports"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    settlement_file_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("settlement_files.id"), unique=True
    )
    run_date: Mapped[date] = mapped_column(Date)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    settlement_file: Mapped["SettlementFile"] = relationship(back_populates="report")
    differences: Mapped[list["ReconciliationDifference"]] = relationship(
        back_populates="report"
    )
