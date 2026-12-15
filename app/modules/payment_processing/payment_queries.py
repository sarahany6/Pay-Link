"""Read functions Payment Processing offers to other modules.

First user: Reconciliation. They return PaymentSummary, a frozen copy of the
columns a caller needs, never a Payment object, so another module cannot
change a payment except through the outcome functions (complete_payment,
fail_payment). The rows come from PaymentRepository, the only place that
talks to the payments table.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Row
from sqlalchemy.orm import Session

from app.modules.payment_processing.repository import PaymentRepository


@dataclass(frozen=True)
class PaymentSummary:
    id: int
    reference: str
    biller_service_id: int
    state: str
    bill_amount: Decimal
    fee: Decimal
    created_at: datetime
    requery_count: int


def _summary(row: Row) -> PaymentSummary:
    return PaymentSummary(**row._asdict())


def get_payments_by_references(
    session: Session, references: Collection[str]
) -> dict[str, PaymentSummary]:
    """{reference: summary} for every reference PayLink has; others are absent."""
    if not references:
        return {}
    rows = PaymentRepository(session).summary_rows_by_references(set(references))
    return {row.reference: _summary(row) for row in rows}


def list_payments_for_services(
    session: Session,
    biller_service_ids: Collection[int],
    *,
    created_from: datetime,
    created_before: datetime,
    states: Collection[str],
) -> list[PaymentSummary]:
    """Payments of these services in these states, created in [from, before).

    Ordered by id. No services or no states gives [] without a query.
    """
    if not biller_service_ids or not states:
        return []
    rows = PaymentRepository(session).summary_rows_for_services(
        set(biller_service_ids),
        created_from=created_from,
        created_before=created_before,
        states=set(states),
    )
    return [_summary(row) for row in rows]
