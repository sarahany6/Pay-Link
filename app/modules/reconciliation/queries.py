"""Read functions for the reconciliation routes and the nightly run."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.reconciliation.models import (
    ReconciliationDifference,
    ReconciliationReport,
    SettlementFile,
)


def get_settlement_file(session: Session, settlement_file_id: int) -> SettlementFile | None:
    return session.get(SettlementFile, settlement_file_id)


def get_report_for_file(
    session: Session, settlement_file_id: int
) -> ReconciliationReport | None:
    """The file's report; None while the file has not been reconciled."""
    return session.scalars(
        select(ReconciliationReport)
        .where(ReconciliationReport.settlement_file_id == settlement_file_id)
    ).first()


def differences_of(session: Session, report_id: int) -> list[ReconciliationDifference]:
    """The report's differences in the order reconcile wrote them."""
    return list(
        session.scalars(
            select(ReconciliationDifference)
            .where(ReconciliationDifference.reconciliation_report_id == report_id)
            .order_by(ReconciliationDifference.id)
        )
    )


def unreconciled_file_ids(session: Session, business_date: date) -> list[int]:
    """Ids of the business date's settlement files without a report, lowest first."""
    return list(
        session.scalars(
            select(SettlementFile.id)
            .outerjoin(
                ReconciliationReport,
                ReconciliationReport.settlement_file_id == SettlementFile.id,
            )
            .where(
                SettlementFile.business_date == business_date,
                ReconciliationReport.id.is_(None),
            )
            .order_by(SettlementFile.id)
        )
    )
