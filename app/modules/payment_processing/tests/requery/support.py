"""Shared test helpers for the re-query scheduler tests: constants, the fake
biller (StatusBiller) and the setup functions. The fixtures are in conftest.py.

Setup builds a real held payment the same way the pay-a-bill flow leaves it:
create_payment -> FundsHeld (hold_funds) -> SentToBiller (-> Unknown). The
times the scheduler reads (when the payment entered SentToBiller or Unknown,
next_requery_at, requery_count) are then set with a plain UPDATE, so every
test works with fixed times instead of the real clock.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, update

from app.modules.accounts_wallet.models import LedgerEntry
from app.modules.accounts_wallet.services import get_held_for_payment, hold_funds
from app.modules.biller_integration import BillerAdapter, BillerOutcome, BillerResult
from app.modules.payment_processing import (
    Payment,
    PaymentStateChange,
    create_payment,
    transition,
)

D = Decimal
START_BALANCE = D("2000.00")
BILL = D("100.00")
FEE = D("2.50")
HELD = BILL + FEE
SETUP = "system:test"
T0 = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)  # when the test payment became Unknown
BILLER_REFERENCE = "TB-REQ-1"
REFUSAL_REASON = "The account is closed"
UNREACHABLE = "The biller is unreachable"


def minutes(n):
    return timedelta(minutes=n)


# ---- the biller's answers -------------------------------------------------------------
def success():
    return BillerResult(BillerOutcome.SUCCESS, biller_reference=BILLER_REFERENCE)


def refused(reason=REFUSAL_REASON):
    return BillerResult(BillerOutcome.FAILED, error_code="E-42", reason=reason)


def still_unknown():
    return BillerResult(BillerOutcome.UNKNOWN, reason=UNREACHABLE)


@dataclass
class StatusBiller(BillerAdapter):
    """A BillerAdapter whose query_status answers the test chooses.

    answers maps a payment reference to a BillerResult, or to an exception the
    call raises. A reference with no answer gets UNKNOWN (what the real
    adapters return after a timeout). Every queried reference is recorded.
    """

    answers: dict = field(default_factory=dict)
    queried: list = field(default_factory=list)

    def inquire(self, account_number):
        raise AssertionError("the scheduler must never inquire")

    def pay(self, payment_reference, account_number, amount):
        raise AssertionError("the scheduler must never pay again")

    def query_status(self, payment_reference):
        self.queried.append(payment_reference)
        answer = self.answers.get(payment_reference, still_unknown())
        if isinstance(answer, Exception):
            raise answer
        return answer


# ---- setup ---------------------------------------------------------------------------
def sent_payment(session, *, customer_id, biller_service_id, wallet_id, key):
    """A payment holding BILL + FEE on the wallet, in SentToBiller."""
    payment, _ = create_payment(
        session,
        customer_id=customer_id,
        idempotency_key=key,
        biller_service_id=biller_service_id,
        bill_amount=BILL,
        fee=FEE,
        customer_inputs={"account_number": "12345"},
    )
    transition(session, payment.id, "FundsHeld", trigger_source=SETUP)
    hold_funds(
        session,
        wallet_id=wallet_id,
        payment_id=payment.id,
        amount=HELD,
        who=SETUP,
        why="test setup",
    )
    transition(session, payment.id, "SentToBiller", trigger_source=SETUP)
    session.flush()
    return payment


def entered_state_at(session, payment_id, state, at):
    """Set when the payment entered `state` (its history row's changed_at)."""
    session.execute(
        update(PaymentStateChange)
        .where(
            PaymentStateChange.payment_id == payment_id,
            PaymentStateChange.to_state == state,
        )
        .values(changed_at=at)
    )
    session.flush()


def make_unknown(session, payment_id, *, since=T0, requery_count=0, next_at="schedule"):
    """Move a SentToBiller payment to Unknown as of `since`.

    next_at defaults to what the schedule gives after requery_count tries
    (1, 5 and 15 minutes after `since`, None after the 3rd).
    """
    transition(session, payment_id, "Unknown", trigger_source=SETUP)
    session.flush()
    entered_state_at(session, payment_id, "Unknown", since)
    if next_at == "schedule":
        delays = (1, 5, 15)
        next_at = since + minutes(delays[requery_count]) if requery_count < 3 else None
    session.execute(
        update(Payment)
        .where(Payment.id == payment_id)
        .values(requery_count=requery_count, next_requery_at=next_at)
    )
    session.flush()
    session.expire_all()  # no object in the session keeps the old values


def fresh(session, payment_id):
    """The payment as it is in the database now."""
    session.expire_all()
    return session.get(Payment, payment_id)


def history(session, payment_id):
    """(to_state, trigger_source) of every history row of the payment, in order."""
    rows = session.execute(
        select(PaymentStateChange.to_state, PaymentStateChange.trigger_source)
        .where(PaymentStateChange.payment_id == payment_id)
        .order_by(PaymentStateChange.id)
    )
    return [tuple(row) for row in rows]


def ledger_count(session, payment_id, entry_type):
    return session.scalar(
        select(func.count())
        .select_from(LedgerEntry)
        .where(LedgerEntry.payment_id == payment_id, LedgerEntry.entry_type == entry_type)
    )


def held_for(session, wallet_id, payment_id):
    return get_held_for_payment(session, wallet_id, payment_id)
