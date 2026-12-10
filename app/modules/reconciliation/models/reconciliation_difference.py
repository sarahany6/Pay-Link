"""reconciliation_differences table: one difference found between PayLink's
records and a settlement file.

payment_id points to payments (Payment Processing module), so it is a plain
string ForeignKey; no model of that module is imported here.
"""

from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.shared.database.base import Base

if TYPE_CHECKING:
    from app.modules.reconciliation.models.reconciliation_report import (
        ReconciliationReport,
    )


class ReconciliationDifference(Base):
    __tablename__ = "reconciliation_differences"
    __table_args__ = (
        CheckConstraint(
            "difference_type IN ('MissingInPayLink','MissingInSettlement',"
            "'StatusMismatch')",
            name="difference_type_valid",
        ),
        CheckConstraint(
            "difference_type <> 'MissingInPayLink' OR "
            "(payment_id IS NULL AND paylink_state IS NULL)",
            name="missing_in_paylink_has_no_payment",
        ),
        CheckConstraint(
            "difference_type = 'MissingInPayLink' OR payment_id IS NOT NULL",
            name="other_types_need_payment",
        ),
        CheckConstraint(
            "paylink_state IS NULL OR paylink_state IN ('Initiated','FundsHeld',"
            "'SentToBiller','Completed','Failed','Unknown','Rejected','Refunded')",
            name="paylink_state_valid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reconciliation_report_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("reconciliation_reports.id")
    )
    payment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("payments.id")
    )
    difference_type: Mapped[str] = mapped_column(String(25))
    payment_reference: Mapped[str] = mapped_column(String(40))
    paylink_state: Mapped[str | None] = mapped_column(String(15))
    settlement_status: Mapped[str | None] = mapped_column(String(30))
    reviewed: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )

    report: Mapped["ReconciliationReport"] = relationship(back_populates="differences")
