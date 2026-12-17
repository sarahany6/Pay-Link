"""run_nightly_reconciliation: reconcile every new settlement file of one day.

The scheduler (app/scheduler.py) calls it once a night with SessionLocal.
Each file is reconciled in its own session and committed on its own, so one
bad file cannot undo or stop the others: its error is logged, its session is
rolled back (closed without a commit), and the run goes on. A second run for
the same day finds only the files still without a report.

After a file's commit, on_outcome is called for every payment that file
completed or failed, so the customer gets the SMS/push. A rolled-back file
notifies nobody.
"""

import logging
from collections.abc import Callable
from datetime import date

from sqlalchemy.orm import Session

from app.modules.payment_processing import PaymentOutcome, notify_safely
from app.modules.reconciliation.queries import unreconciled_file_ids
from app.modules.reconciliation.reconciliation_service import reconcile

logger = logging.getLogger(__name__)


def run_nightly_reconciliation(
    session_factory: Callable[[], Session],
    business_date: date,
    *,
    on_outcome: Callable[[PaymentOutcome], None] | None = None,
) -> list[int]:
    """Reconcile the business date's files that have no report yet.

    Returns the ids of the reports written, in file order. run_date is left to
    reconcile's default (today in Cairo). on_outcome (optional) is told about
    every payment a committed file completed or failed.
    """
    with session_factory() as session:
        file_ids = unreconciled_file_ids(session, business_date)

    report_ids = []
    for file_id in file_ids:
        resolved: list[PaymentOutcome] = []
        try:
            with session_factory() as session:
                report_id = reconcile(session, file_id, resolved=resolved).id
                session.commit()
        except Exception:  # the night job must go on with the other files
            logger.exception("nightly reconciliation of settlement file %s failed", file_id)
            continue
        report_ids.append(report_id)
        if on_outcome is not None:  # after the commit only
            for outcome in resolved:
                notify_safely(on_outcome, outcome)
    return report_ids
