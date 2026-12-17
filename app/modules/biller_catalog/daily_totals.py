"""Daily totals per biller for the admin (US-28): payments, bill amounts, fees,
commissions and failures of one Cairo day.

Rules:
  - a payment belongs to the Cairo day of its created_at, [00:00, next 00:00),
    the same day rule Reconciliation uses (app/shared/cairo_time.py);
  - payments, bill_amount, fees and commissions count Completed payments;
  - failures count Failed and Refunded payments (a failed payment ends as
    Refunded once its hold is released); Rejected and in-flight payments are
    not counted;
  - every biller is listed, active or not, zeros included, sorted by name.

The payments come from Payment Processing and the commissions from Fees and
Commissions, through their public interfaces. This file is not exported from
the package: only the admin routes use it, and keeping it out of
biller_catalog/__init__.py avoids an import cycle (Payment Processing
imports the catalog).
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.biller_catalog.models import Biller
from app.modules.biller_catalog.queries import service_ids_for_biller
from app.modules.fees_commissions import commission_amounts_for_payments
from app.modules.payment_processing import list_payments_for_services
from app.shared.cairo_time import cairo_day_bounds
from app.shared.money import to_money

COMPLETED = "Completed"
FAILURE_STATES = ("Failed", "Refunded")


@dataclass(frozen=True)
class BillerDailyTotal:
    """One biller's totals for one day."""

    biller_id: int
    biller_name: str
    payments: int  # Completed payments
    bill_amount: Decimal  # sum of their bill amounts
    fees: Decimal  # fees earned on them
    commissions: Decimal  # commissions paid to agents on them
    failures: int  # Failed and Refunded payments


def _total(values) -> Decimal:
    return to_money(sum(values, Decimal(0)))


def daily_totals(session: Session, day: date) -> list[BillerDailyTotal]:
    """One row per biller for the Cairo day, sorted by biller name. Read only.

    Raises TypeError if day is not a date (a datetime is refused too: the
    day is a calendar day, not a moment).
    """
    if not isinstance(day, date) or isinstance(day, datetime):
        raise TypeError("day must be a date")
    start, end = cairo_day_bounds(day)
    billers = session.execute(select(Biller.id, Biller.name).order_by(Biller.name)).all()

    totals = []
    for biller in billers:
        payments = list_payments_for_services(
            session,
            service_ids_for_biller(session, biller.id),
            created_from=start,
            created_before=end,
            states=(COMPLETED, *FAILURE_STATES),
        )
        completed = [payment for payment in payments if payment.state == COMPLETED]
        commissions = commission_amounts_for_payments(
            session, [payment.id for payment in completed]
        )
        totals.append(
            BillerDailyTotal(
                biller_id=biller.id,
                biller_name=biller.name,
                payments=len(completed),
                bill_amount=_total(payment.bill_amount for payment in completed),
                fees=_total(payment.fee for payment in completed),
                commissions=_total(commissions.values()),
                failures=len(payments) - len(completed),
            )
        )
    return totals
