"""The re-query scheduler's jobs for payments the biller left unanswered.

Command pattern. A RequeryPaymentCommand is one job: "ask the biller again
about this one Unknown payment". Making it reads and calls nothing; execute()
does the whole job inside the session it is given. run_due_requeries is the
invoker: it finds the due payments, makes one command for each and runs each
in its own session and transaction, so one bad job is logged and skipped
while the others still run, and it notifies the customer only after a commit.
The runner (app/scheduler.py) only calls run_due_requeries, never the biller.

execute() (brief: re-query 1, 5 and 15 minutes after the payment became
Unknown, then wait for reconciliation; Unknown is never refunded automatically):
  1. lock the payment (SELECT ... FOR UPDATE); skip it, writing nothing, if it
     is no longer Unknown or not due (next_requery_at empty or later than
     now). A second runner that waited for the lock therefore never asks the
     biller twice;
  2. ask the biller with query_status. The lock is kept during that call
     (at most the biller timeout), so a callback or reconciliation for the
     same payment waits and the first event still wins;
  3. SUCCESS -> complete_payment, FAILED -> fail_payment (hold released,
     Refunded); anything else -> still Unknown, money still held, next try
     from the schedule (none after the 3rd: reconciliation decides).
Every try adds 1 to requery_count. Nothing is committed in execute().

sweep_stale_sent_to_biller closes pay_bill's known gap: a payment left in
SentToBiller longer than the biller timeout plus a margin (the process died
between pay_bill's two transactions, or a callback never came) is moved to
Unknown with its first re-query time. It is not failed and nobody is told.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.config import RULES
from app.modules.biller_catalog import get_service_for_payment
from app.modules.biller_integration import BillerOutcome, BillerResult
from app.modules.biller_integration import get_adapter as get_biller_adapter
from app.modules.payment_processing.models import Payment
from app.modules.payment_processing.pay_flow import (
    AdapterFactory,
    OnOutcome,
    PaymentOutcome,
    notify_nobody,
    notify_safely,
    outcome_of,
)
from app.modules.payment_processing.payment_outcomes import (
    complete_payment,
    fail_payment,
)
from app.modules.payment_processing.payment_service import (
    MAX_STATUS_REASON,
    transition,
)
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.retry_schedule import next_requery_at
from app.modules.payment_processing.state import InvalidTransition

logger = logging.getLogger(__name__)

REQUERY_TRIGGER = "scheduler:requery"  # trigger_source / audit "who" of a re-query
SWEEP_TRIGGER = "scheduler:stale-sweep"  # trigger_source of the sweep's move
UNKNOWN = "Unknown"
QUERY_FAILED_REASON = "the biller reported the payment as failed"  # FAILED, no reason
QUERY_ERROR_REASON = "the status query failed"
STALE_REASON = "no biller answer after {} seconds"


class RequeryPaymentCommand:
    """One re-query job for one Unknown payment (see the module docstring)."""

    def __init__(
        self,
        payment_id: int,
        *,
        now: datetime,
        get_adapter: AdapterFactory = get_biller_adapter,
    ) -> None:
        self.payment_id = payment_id
        self.now = now
        self._get_adapter = get_adapter

    def execute(self, session: Session) -> PaymentOutcome | None:
        """Run the job. Returns the outcome if the payment was completed or
        failed (the caller notifies after its commit), else None.

        Raises the errors of get_adapter (e.g. an unknown biller) and of
        complete_payment / fail_payment; the caller rolls back.
        """
        repository = PaymentRepository(session)
        payment = repository.get_for_update(self.payment_id)
        if payment is None or not self._is_due(payment):
            return None

        service = get_service_for_payment(session, payment.biller_service_id)
        adapter = self._get_adapter(service.integration_key)
        result = _ask(adapter, payment.reference)
        tries = payment.requery_count + 1

        if result.outcome == BillerOutcome.SUCCESS:
            payment = complete_payment(
                session,
                payment.id,
                trigger_source=REQUERY_TRIGGER,
                biller_reference=result.biller_reference,
            ).payment
            return _settled(session, payment, tries)
        if result.outcome == BillerOutcome.FAILED:
            payment = fail_payment(
                session,
                payment.id,
                trigger_source=REQUERY_TRIGGER,
                reason=_failure_reason(result.reason),
            )
            return _settled(session, payment, tries)

        # UNKNOWN, PENDING or an error: still Unknown, the money stays held
        unknown_since = repository.unknown_since(payment.id) or self.now
        payment.requery_count = tries
        payment.next_requery_at = next_requery_at(unknown_since, tries)
        session.flush()
        return None

    def _is_due(self, payment: Payment) -> bool:
        return (
            payment.state == UNKNOWN
            and payment.next_requery_at is not None
            and payment.next_requery_at <= self.now
        )


def _ask(adapter, reference: str) -> BillerResult:
    """query_status, where any error (timeout, unreachable biller, adapter bug)
    counts as no answer: the payment simply stays Unknown."""
    try:
        return adapter.query_status(reference)
    except Exception:
        logger.warning("status query for payment %s failed", reference, exc_info=True)
        return BillerResult(BillerOutcome.UNKNOWN, reason=QUERY_ERROR_REASON)


def _failure_reason(text: str | None) -> str:
    chosen = text if text and text.strip() else QUERY_FAILED_REASON
    return chosen[:MAX_STATUS_REASON]


def _settled(session: Session, payment: Payment, tries: int) -> PaymentOutcome:
    """Count the try on a payment that is now final; no more re-queries."""
    # set after the outcome: its locked re-read would overwrite this change
    payment.requery_count = tries
    payment.next_requery_at = None
    session.flush()
    return outcome_of(payment)


# ---- the invoker ------------------------------------------------------------------------
def due_requery_ids(session: Session, now: datetime) -> list[int]:
    """Unknown payments with next_requery_at <= now, earliest first."""
    return PaymentRepository(session).due_for_requery_ids(now)


def run_due_requeries(
    session_factory: Callable[[], Session],
    now: datetime,
    *,
    adapter_factory: AdapterFactory = get_biller_adapter,
    on_outcome: OnOutcome = notify_nobody,
) -> list[int]:
    """Run one RequeryPaymentCommand per due payment, each committed on its own.

    Returns the ids of the jobs that ran to the end. A job that raises is
    logged and rolled back; it stays due and is tried again on the next run.
    """
    with session_factory() as session:
        due = due_requery_ids(session, now)

    ran = []
    for payment_id in due:
        command = RequeryPaymentCommand(payment_id, now=now, get_adapter=adapter_factory)
        try:
            with session_factory() as session:
                outcome = command.execute(session)
                session.commit()
        except Exception:  # one bad job must not stop the others
            logger.exception("re-query of payment %s failed; it is rolled back", payment_id)
            continue
        ran.append(payment_id)
        if outcome is not None:  # after the commit: never tell about a rolled-back change
            notify_safely(on_outcome, outcome)
    return ran


# ---- the stale SentToBiller sweep -------------------------------------------------------
def sweep_stale_sent_to_biller(
    session_factory: Callable[[], Session],
    now: datetime,
    *,
    timeout_seconds: int = RULES.biller_timeout_seconds,
    margin_seconds: int = RULES.stale_sent_margin_seconds,
) -> list[int]:
    """Move every payment stuck in SentToBiller too long to Unknown.

    Each payment is moved in its own committed session. Returns the ids moved,
    oldest first. A payment another event moved first is skipped.
    """
    limit = timeout_seconds + margin_seconds
    with session_factory() as session:
        stale = PaymentRepository(session).stale_sent_to_biller_ids(
            now - timedelta(seconds=limit)
        )

    moved = []
    for payment_id in stale:
        try:
            with session_factory() as session:
                _mark_unknown(session, payment_id, now, STALE_REASON.format(limit))
                session.commit()
        except InvalidTransition:  # a callback or the pay flow answered first
            continue
        except Exception:
            logger.exception("stale sweep of payment %s failed; it is rolled back", payment_id)
            continue
        moved.append(payment_id)
    return moved


def _mark_unknown(session: Session, payment_id: int, now: datetime, reason: str) -> None:
    payment = transition(
        session, payment_id, UNKNOWN, trigger_source=SWEEP_TRIGGER, reason=reason
    )
    # set after transition(): its locked re-read would overwrite this change
    payment.next_requery_at = next_requery_at(now, payment.requery_count)
    session.flush()
