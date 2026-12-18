"""Read functions Fees and Commissions offers to other modules.

First user: the admin daily totals (Biller Catalog). Results are plain
values, never model objects.
"""

from collections.abc import Collection
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.fees_commissions.models import Commission


def commission_amounts_for_payments(
    session: Session, payment_ids: Collection[int]
) -> dict[int, Decimal]:
    """{payment_id: commission amount} for the payments that have a commission.

    A payment without one is absent (the caller counts 0.00). No ids gives {}
    without a query.
    """
    ids = set(payment_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(Commission.payment_id, Commission.amount).where(Commission.payment_id.in_(ids))
    )
    return {row.payment_id: row.amount for row in rows}
