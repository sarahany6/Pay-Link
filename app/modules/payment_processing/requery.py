"""The re-query scheduler's jobs for payments the biller left unanswered.

Command pattern. Each job is a command object for one payment: making it
reads and calls nothing, and execute(session) does the whole job inside the
session it is given, without committing. Two commands share that shape
(PaymentJob):
  RequeryPaymentCommand    ask the biller again about one Unknown payment
  MarkStaleUnknownCommand  move one payment stuck in SentToBiller to Unknown
_run_each is the invoker: it runs every command in its own session and
transaction, so one bad job is logged and rolled back while the others still
run. run_due_requeries and sweep_stale_sent_to_biller only choose the
payments, build the commands and hand them to it; the runner
(app/scheduler.py) only calls those two functions, never the biller.

RequeryPaymentCommand.execute (brief: re-query 1, 5 and 15 minutes after the
payment became Unknown, then wait for reconciliation; Unknown is never
refunded automatically):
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
Every try adds 1 to requery_count.

MarkStaleUnknownCommand closes pay_bill's old gap: a payment left in
SentToBiller longer than the biller timeout plus a margin (the process died
between pay_bill's two transactions, or a callback never came) is moved to
Unknown with its first re-query time. It is not failed and nobody is told.
"""

import logging
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from typing import Protocol

from sqlalchemy.orm import Session

from app.config import RULES
from app.modules.biller_catalog import get_service_for_payment
from app.modules.biller_integration import BillerAdapter, BillerOutcome, BillerResult
from app.modules.biller_integration import get_adapter as get_biller_adapter
from app.modules.payment_processing.models import Payment
from app.modules.payment_processing.pay_flow import (
    AdapterFactory,
    OnOutcome,
    PaymentOutcome,
    notify_nobody,
    notify_safely,
    outcome_of,
    status_reason_or,
)
from app.modules.payment_processing.payment_outcomes import (
    complete_payment,
    fail_payment,
)
from app.modules.payment_processing.payment_service import transition
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.retry_schedule import next_requery_at
from app.modules.payment_processing.state.states import SentToBiller, Unknown

logger = logging.getLogger(__name__)

REQUERY_TRIGGER = "scheduler:requery"  # trigger_source / audit "who" of a re-query
SWEEP_TRIGGER = "scheduler:stale-sweep"  # trigger_source of the sweep's move
QUERY_FAILED_REASON = "the biller reported the payment as failed"  # FAILED, no reason
QUERY_ERROR_REASON = "the status query failed"
STALE_REASON = "no biller answer after {} seconds"


class PaymentJob(Protocol):
    """The Command interface: one job for one payment."""

    payment_id: int

    def execute(self, session: Session) -> object:
        """Do the whole job in `session`; never commit."""


# ---- the commands -----------------------------------------------------------------------
class RequeryPaymentCommand:
    """Ask the biller again about one Unknown payment (see the module docstring)."""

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
        failed (the invoker notifies after its commit), else None.

        Raises the errors of get_adapter (e.g. an unknown biller) and of
        complete_payment / fail_payment; the invoker rolls back.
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
                reason=status_reason_or(result.reason, QUERY_FAILED_REASON),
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
            payment.state == Unknown.name
            and payment.next_requery_at is not None
            and payment.next_requery_at <= self.now
        )


class MarkStaleUnknownCommand:
    """Move one payment stuck in SentToBiller to Unknown, with its first re-query time."""

    def __init__(self, payment_id: int, *, now: datetime, reason: str) -> None:
        self.payment_id = payment_id
        self.now = now
        self.reason = reason

    def execute(self, session: Session) -> bool:
        """True if the payment was moved; False if another event (a callback,
        the pay flow) already moved it out of SentToBiller."""
        payment = PaymentRepository(session).get_for_update(self.payment_id)
        if payment is None or payment.state != SentToBiller.name:
            return False
        payment = transition(
            session, payment.id, Unknown.name, trigger_source=SWEEP_TRIGGER, reason=self.reason
        )
        # set after transition(): its locked re-read would overwrite this change
        payment.next_requery_at = next_requery_at(self.now, payment.requery_count)
        session.flush()
        return True


def _ask(adapter: BillerAdapter, reference: str) -> BillerResult:
    """query_status, where any error (timeout, unreachable biller, adapter bug)
    counts as no answer: the payment simply stays Unknown."""
    try:
        return adapter.query_status(reference)
    except Exception:
        logger.warning("status query for payment %s failed", reference, exc_info=True)
        return BillerResult(BillerOutcome.UNKNOWN, reason=QUERY_ERROR_REASON)


def _settled(session: Session, payment: Payment, tries: int) -> PaymentOutcome:
    """Count the try on a payment that is now final; no more re-queries."""
    # set after the outcome: its locked re-read would overwrite this change
    payment.requery_count = tries
    payment.next_requery_at = None
    session.flush()
    return outcome_of(payment)


# ---- the invoker ------------------------------------------------------------------------
def _run_each(
    session_factory: Callable[[], Session], jobs: Iterable[PaymentJob], name: str
) -> list[tuple[int, object]]:
    """Run every job in its own session and commit it on its own.

    Returns (payment_id, result) of the jobs that were committed, in order. A
    job that raises is logged and rolled back (closed without a commit); it is
    left as it was, so the next run tries it again.
    """
    done = []
    for job in jobs:
        try:
            with session_factory() as session:
                result = job.execute(session)
                session.commit()
        except Exception:  # one bad job must not stop the others
            logger.exception("%s of payment %s failed; it is rolled back", name, job.payment_id)
            continue
        done.append((job.payment_id, result))
    return done


# ---- what the runner calls --------------------------------------------------------------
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
    """Run one RequeryPaymentCommand per due payment; notify after the commits.

    Returns the ids of the jobs that were committed.
    """
    with session_factory() as session:
        due = due_requery_ids(session, now)
    jobs = (
        RequeryPaymentCommand(payment_id, now=now, get_adapter=adapter_factory)
        for payment_id in due
    )
    done = _run_each(session_factory, jobs, "re-query")
    for _, outcome in done:
        if outcome is not None:  # committed: never tell about a rolled-back change
            notify_safely(on_outcome, outcome)
    return [payment_id for payment_id, _ in done]


def sweep_stale_sent_to_biller(
    session_factory: Callable[[], Session],
    now: datetime,
    *,
    timeout_seconds: int = RULES.biller_timeout_seconds,
    margin_seconds: int = RULES.stale_sent_margin_seconds,
) -> list[int]:
    """Move every payment stuck in SentToBiller too long to Unknown.

    Returns the ids moved, oldest first.
    """
    limit = timeout_seconds + margin_seconds
    with session_factory() as session:
        stale = PaymentRepository(session).stale_sent_to_biller_ids(
            now - timedelta(seconds=limit)
        )
    reason = STALE_REASON.format(limit)
    jobs = (MarkStaleUnknownCommand(payment_id, now=now, reason=reason) for payment_id in stale)
    done = _run_each(session_factory, jobs, "stale sweep")
    return [payment_id for payment_id, moved in done if moved]
