"""run_nightly_reconciliation: reconcile every new settlement file of one day.

The scheduler (the next step, not built yet) will call it once a night with
SessionLocal.
Each file is reconciled in its own session and committed on its own, so one
bad file cannot undo or stop the others: its error is logged, its session is
rolled back (closed without a commit), and the run goes on. A second run for
the same day finds only the files still without a report.
"""

import logging
from collections.abc import Callable
from datetime import date

from sqlalchemy.orm import Session

from app.modules.reconciliation.queries import unreconciled_file_ids
from app.modules.reconciliation.reconciliation_service import reconcile

logger = logging.getLogger(__name__)


def run_nightly_reconciliation(
    session_factory: Callable[[], Session], business_date: date
) -> list[int]:
    """Reconcile the business date's files that have no report yet.

    Returns the ids of the reports written, in file order. run_date is left to
    reconcile's default (today in Cairo).
    """
    with session_factory() as session:
        file_ids = unreconciled_file_ids(session, business_date)

    report_ids = []
    for file_id in file_ids:
        try:
            with session_factory() as session:
                report_id = reconcile(session, file_id).id
                session.commit()
        except Exception:  # the night job must go on with the other files
            logger.exception("nightly reconciliation of settlement file %s failed", file_id)
            continue
        report_ids.append(report_id)
    return report_ids
