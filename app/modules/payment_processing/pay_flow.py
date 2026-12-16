"""Pay a bill: the inquiry, then the payment (Pay a Bill sequence diagram).

inquire_bill  step 1: look the bill up at the biller and quote the fee. A
              failed inquiry ends the flow; no Payment is created.
pay_bill      steps 2 to 7: idempotent create, fraud check, hold, send to the
              biller, record the biller's answer, notify.

Commit boundaries of pay_bill. Unlike the other services of this module,
pay_bill commits itself, because the payment must be durable in SentToBiller
before the biller is called and no transaction or row lock may stay open
during that network call. So it takes a session factory, not a session:

  transaction 1  create the payment (or find the first one for this key),
                 check the service limits, run the fraud check, hold the money
                 (the wallet row is locked only here), move Initiated ->
                 FundsHeld -> SentToBiller, COMMIT. A rejection instead moves
                 Initiated -> Rejected and commits.
  (no session)   call the biller.
  transaction 2  record the answer: Completed, Failed -> Refunded, Unknown
                 (with next_requery_at), or nothing for PENDING (TopUpNet's
                 answer then comes by callback: payment_callbacks.py). COMMIT.
  (no session)   call on_outcome with a frozen copy of the payment.

If the process dies between the two transactions, the payment stays in
SentToBiller with its money held, and a retry with the same key returns it
without calling the biller again, so nobody is charged twice. Nothing resolves
such a payment yet: reconciliation only looks at Completed and Unknown
payments. The re-query stage will move a SentToBiller payment that is older
than the biller timeout plus a margin to Unknown; until then this is a known
gap.

outcome_of, notify_safely and apply_biller_answer are also used by
payment_callbacks.py, so the pay call and a callback record an answer and
notify in exactly the same way. They are not exported from the package.

Other modules are used through their package interfaces only. The fraud check
and the outcome notification are injected (Members 2 and 4 plug them in later);
the defaults allow every payment and notify nobody.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.modules.accounts_wallet.services import (
    AccountBlocked,
    InsufficientFunds,
    get_wallet_for_user,
    hold_funds,
)
from app.modules.biller_catalog import ServiceForPayment, get_service_for_payment
from app.modules.biller_integration import (
    BillerAdapter,
    BillerOutcome,
    BillerResult,
    BillerUnavailableError,
)
from app.modules.biller_integration import get_adapter as get_biller_adapter
from app.modules.fees_commissions import quote_fee
from app.modules.payment_processing.exceptions import (
    BillInquiryUnavailable,
    PaymentRequestInvalid,
)
from app.modules.payment_processing.models import Payment
from app.modules.payment_processing.payment_outcomes import (
    complete_payment,
    fail_payment,
)
from app.modules.payment_processing.payment_service import (
    MAX_STATUS_REASON,
    create_payment,
    transition,
)
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.retry_schedule import next_requery_at
from app.modules.payment_processing.state import InvalidTransition

logger = logging.getLogger(__name__)

# The reasons shown to the customer (stored in payments.status_reason).
NOT_AVAILABLE = "service is not available"
NO_ACCOUNT_FIELD = "service has no account number field"
MISSING_FIELD = "missing required field: {}"
BELOW_MINIMUM = "amount is below the {} EGP minimum"
ABOVE_MAXIMUM = "amount is above the {} EGP maximum"
INSUFFICIENT_FUNDS = "insufficient funds"
ACCOUNT_BLOCKED = "account is blocked"
FRAUD_FALLBACK = "rejected by a fraud rule"  # a rejection that gave no reason
REFUSED_FALLBACK = "the biller refused the payment"  # a refusal that gave no reason
INQUIRY_UNAVAILABLE = "the bill inquiry is unavailable, please try again later"
ADAPTER_ERROR = "the biller adapter failed unexpectedly"
HOLD_WHY = "hold for bill payment {}"


# ---- the data the flow hands out -----------------------------------------------------
@dataclass(frozen=True)
class BillInquiry:
    """The result of inquire_bill: what the customer sees and then confirms."""

    biller_service_id: int
    customer_inputs: Mapping[str, Any]  # read-only copy of the customer's inputs
    account_number: str  # the first required field's value, sent to the biller
    bill_amount: Decimal
    fee: Decimal
    total: Decimal


@dataclass(frozen=True)
class PaymentCheckRequest:
    """What the injected fraud check is told about the payment."""

    customer_id: int
    payment_id: int
    agent_id: int | None
    biller_service_id: int
    bill_amount: Decimal
    fee: Decimal
    total: Decimal
    now: datetime


@dataclass(frozen=True)
class PaymentOutcome:
    """A frozen copy of a payment: what pay_bill returns and on_outcome gets.

    Being a copy, nothing done with it can change the payment.
    """

    payment_id: int
    reference: str
    customer_id: int
    agent_id: int | None
    state: str
    status_reason: str | None
    bill_amount: Decimal
    fee: Decimal
    biller_reference: str | None


class FraudVerdict(Protocol):
    """The answer of a fraud check. Member 2's FraudDecision has this shape;
    an optional rule_id attribute (the fraud_rules row) is stored when present."""

    rejected: bool
    reason: str | None


@dataclass(frozen=True)
class _Allowed:
    rejected: bool = False
    reason: str | None = None


FraudCheck = Callable[[Session, PaymentCheckRequest], FraudVerdict]
OnOutcome = Callable[[PaymentOutcome], None]
AdapterFactory = Callable[[str], BillerAdapter]


def allow_every_payment(session: Session, request: PaymentCheckRequest) -> FraudVerdict:
    """Default fraud check: allow. Replaced by Member 2's check when it is wired."""
    return _Allowed()


def notify_nobody(outcome: PaymentOutcome) -> None:
    """Default outcome notification: nothing. Replaced by the notifications."""


# ---- small helpers ----------------------------------------------------------------------
def _egp(value: Decimal) -> str:
    """10000.00 -> "10,000", 1000.50 -> "1,000.50" (same style as the fraud checks)."""
    text = f"{value:,.2f}"
    return text.removesuffix(".00")


def _reason(text: str | None, fallback: str) -> str:
    """A reason fit for payments.status_reason: the given text, or the fallback
    when it is missing or blank, cut to the column size."""
    chosen = text if text and text.strip() else fallback
    return chosen[:MAX_STATUS_REASON]


def _actor(customer_id: int, agent_id: int | None) -> str:
    """Who caused the flow's own moves: the agent at the terminal, else the customer."""
    return f"agent:{agent_id}" if agent_id is not None else f"customer:{customer_id}"


def outcome_of(payment: Payment) -> PaymentOutcome:
    """The frozen copy of a payment that callers and on_outcome get."""
    return PaymentOutcome(
        payment_id=payment.id,
        reference=payment.reference,
        customer_id=payment.customer_id,
        agent_id=payment.agent_id,
        state=payment.state,
        status_reason=payment.status_reason,
        bill_amount=payment.bill_amount,
        fee=payment.fee,
        biller_reference=payment.biller_reference,
    )


def _active_service(session: Session, biller_service_id: int) -> ServiceForPayment:
    service = get_service_for_payment(session, biller_service_id)
    if service is None or not service.is_active:
        raise PaymentRequestInvalid(NOT_AVAILABLE)
    return service


def _account_number(service: ServiceForPayment, inputs: Mapping[str, Any]) -> str:
    """Check every required input; the first required field is the account number.

    A missing, non-text or blank value counts as missing.
    """
    if not service.required_fields:
        raise PaymentRequestInvalid(NO_ACCOUNT_FIELD)
    for name in service.required_fields:
        value = inputs.get(name)
        if not isinstance(value, str) or not value.strip():
            raise PaymentRequestInvalid(MISSING_FIELD.format(name))
    return inputs[service.required_fields[0]]


def _limit_reason(service: ServiceForPayment, bill_amount: Decimal) -> str | None:
    """The service's min and max apply to the bill amount; both ends are allowed."""
    if bill_amount < service.min_amount:
        return BELOW_MINIMUM.format(_egp(service.min_amount))
    if bill_amount > service.max_amount:
        return ABOVE_MAXIMUM.format(_egp(service.max_amount))
    return None


def notify_safely(on_outcome: OnOutcome, outcome: PaymentOutcome) -> None:
    """Call on_outcome; its failure is logged and never reaches the payment."""
    try:
        on_outcome(outcome)
    except Exception:  # a notification must never break a payment
        logger.exception(
            "on_outcome failed for payment %s; the payment is not changed",
            outcome.reference,
        )


# ---- step 1: the inquiry ----------------------------------------------------------------
def inquire_bill(
    session: Session,
    *,
    biller_service_id: int,
    customer_inputs: Mapping[str, Any],
    today: date,
    get_adapter: AdapterFactory = get_biller_adapter,
) -> BillInquiry:
    """Look the bill up at the biller and quote the fee. Writes nothing.

    Raises PaymentRequestInvalid (unknown or inactive service, missing
    required input, service without an account field), checked before the
    biller is asked, and BillInquiryUnavailable when the biller cannot be
    reached. No Payment is created in any case.
    """
    service = _active_service(session, biller_service_id)
    account_number = _account_number(service, customer_inputs)
    try:
        bill_amount = get_adapter(service.integration_key).inquire(account_number)
    except BillerUnavailableError as error:
        raise BillInquiryUnavailable(INQUIRY_UNAVAILABLE) from error
    quote = quote_fee(
        session, fee_rule_id=service.fee_rule_id, bill_amount=bill_amount, today=today
    )
    return BillInquiry(
        biller_service_id=service.biller_service_id,
        customer_inputs=MappingProxyType(dict(customer_inputs)),
        account_number=account_number,
        bill_amount=bill_amount,
        fee=quote.fee,
        total=bill_amount + quote.fee,
    )


# ---- steps 2 to 7: the payment -----------------------------------------------------------
@dataclass(frozen=True)
class _SentToBiller:
    """What transaction 1 hands to the biller call: the payment is committed
    in SentToBiller with its money held."""

    payment_id: int
    reference: str
    bill_amount: Decimal
    adapter: BillerAdapter
    trigger_source: str  # "biller:<integration_key>", for the outcome's history row


def pay_bill(
    session_factory: Callable[[], Session],
    *,
    inquiry: BillInquiry,
    customer_id: int,
    idempotency_key: str,
    agent_id: int | None = None,
    get_adapter: AdapterFactory = get_biller_adapter,
    fraud_check: FraudCheck = allow_every_payment,
    on_outcome: OnOutcome = notify_nobody,
) -> tuple[PaymentOutcome, bool]:
    """Pay the inquired bill once. Returns (outcome, created).

    The same (customer, idempotency_key) always returns the first payment as
    it is now, with created False, and does nothing else: no second hold, no
    second biller call, no second notification. The amount and fee come from
    the inquiry; the service's availability and limits are read again here,
    because the admin may have changed them since.

    Raises PaymentRequestInvalid if the service is no longer available (no
    Payment is created). A rejection is not an error: it returns a Rejected
    payment with its reason.
    """
    with session_factory() as session:  # transaction 1
        started, created = _create_and_hold(
            session, inquiry, customer_id, idempotency_key, agent_id, get_adapter, fraud_check
        )

    if isinstance(started, _SentToBiller):
        # the biller call: no session, no transaction, no lock
        result = _send(
            started.adapter, started.reference, inquiry.account_number, started.bill_amount
        )
        with session_factory() as session:  # transaction 2
            payment = _record(session, started.payment_id, result, started.trigger_source)
            session.commit()
            outcome = outcome_of(payment)
    else:  # the first payment of this key, or a rejection
        outcome = started

    if created:  # only the request that created the payment notifies
        notify_safely(on_outcome, outcome)
    return outcome, created


def _create_and_hold(
    session: Session,
    inquiry: BillInquiry,
    customer_id: int,
    idempotency_key: str,
    agent_id: int | None,
    get_adapter: AdapterFactory,
    fraud_check: FraudCheck,
) -> tuple[PaymentOutcome | _SentToBiller, bool]:
    """Transaction 1. Returns (what happened, created) and commits any change.

    The first payment of this key comes back as it is (created False). A new
    payment is either Rejected (an outcome) or held and moved Initiated ->
    FundsHeld -> SentToBiller (a _SentToBiller). Errors roll back everything.
    """
    existing = PaymentRepository(session).get_by_key(customer_id, idempotency_key)
    if existing is not None:
        return outcome_of(existing), False

    service = _active_service(session, inquiry.biller_service_id)
    adapter = get_adapter(service.integration_key)  # an unknown biller fails here
    payment, created = create_payment(
        session,
        customer_id=customer_id,
        idempotency_key=idempotency_key,
        biller_service_id=inquiry.biller_service_id,
        bill_amount=inquiry.bill_amount,
        fee=inquiry.fee,
        customer_inputs=inquiry.customer_inputs,
        agent_id=agent_id,
    )
    if not created:  # another request with this key won the race just now
        return outcome_of(payment), False

    actor = _actor(customer_id, agent_id)
    reason, rule_id = _rejection(session, service, payment, fraud_check)
    if reason is None:
        reason = _hold(session, payment, actor)
    if reason is not None:
        payment = transition(
            session,
            payment.id,
            "Rejected",
            trigger_source=actor,
            reason=reason,
            status_reason=reason,
            rejected_by_fraud_rule_id=rule_id,
        )
        session.commit()
        return outcome_of(payment), True

    transition(session, payment.id, "FundsHeld", trigger_source=actor)
    payment = transition(session, payment.id, "SentToBiller", trigger_source=actor)
    session.commit()
    return _SentToBiller(
        payment_id=payment.id,
        reference=payment.reference,
        bill_amount=payment.bill_amount,
        adapter=adapter,
        trigger_source=f"biller:{service.integration_key}",
    ), True


def _rejection(
    session: Session, service: ServiceForPayment, payment: Payment, fraud_check: FraudCheck
) -> tuple[str | None, int | None]:
    """(reason, fraud rule id) if the payment must be rejected, else (None, None).

    The service limits are checked first, then the injected fraud check.
    """
    reason = _limit_reason(service, payment.bill_amount)
    if reason is not None:
        return reason, None
    request = PaymentCheckRequest(
        customer_id=payment.customer_id,
        payment_id=payment.id,
        agent_id=payment.agent_id,
        biller_service_id=payment.biller_service_id,
        bill_amount=payment.bill_amount,
        fee=payment.fee,
        total=payment.bill_amount + payment.fee,
        now=datetime.now(UTC),
    )
    decision = fraud_check(session, request)
    if not decision.rejected:
        return None, None
    # FraudDecision has no rule_id yet (asked of Member 2); store it when it is there
    return _reason(decision.reason, FRAUD_FALLBACK), getattr(decision, "rule_id", None)


def _hold(session: Session, payment: Payment, actor: str) -> str | None:
    """Hold bill + fee on the customer's wallet; return a rejection reason or None.

    The wallet locks its row, checks the owner and the balance, and writes
    nothing when it refuses, so the payment is still Initiated and can be
    Rejected (FundsHeld cannot move to Rejected, so the move comes after).
    """
    wallet = get_wallet_for_user(session, payment.customer_id)
    try:
        hold_funds(
            session,
            wallet_id=wallet.id,
            payment_id=payment.id,
            amount=payment.bill_amount + payment.fee,
            who=actor,
            why=HOLD_WHY.format(payment.reference),
        )
    except InsufficientFunds:
        return INSUFFICIENT_FUNDS
    except AccountBlocked:
        return ACCOUNT_BLOCKED
    return None


def _send(adapter: BillerAdapter, reference: str, account: str, amount: Decimal) -> BillerResult:
    """Call the biller. Adapters never raise (a timeout comes back as UNKNOWN), but
    if one does, the payment is treated as Unknown: the money stays held."""
    try:
        return adapter.pay(reference, account, amount)
    except Exception:  # the payment is already SentToBiller
        logger.exception("biller adapter raised for payment %s", reference)
        return BillerResult(BillerOutcome.UNKNOWN, reason=ADAPTER_ERROR)


def apply_biller_answer(
    session: Session, payment_id: int, result: BillerResult, trigger_source: str
) -> Payment:
    """Store the biller's answer (from the pay call or a callback); return the payment.

    SUCCESS -> Completed, FAILED -> Failed -> Refunded (reason kept), UNKNOWN ->
    Unknown with next_requery_at. PENDING changes nothing (the answer comes by
    callback). Nothing is committed here.

    Raises InvalidTransition when another event already moved the payment;
    nothing is written then. The caller decides what that means.
    """
    if result.outcome == BillerOutcome.SUCCESS:
        return complete_payment(
            session,
            payment_id,
            trigger_source=trigger_source,
            biller_reference=result.biller_reference,
        ).payment
    if result.outcome == BillerOutcome.FAILED:
        return fail_payment(
            session,
            payment_id,
            trigger_source=trigger_source,
            reason=_reason(result.reason, REFUSED_FALLBACK),
        )
    if result.outcome == BillerOutcome.UNKNOWN:
        payment = transition(
            session, payment_id, "Unknown", trigger_source=trigger_source, reason=result.reason
        )
        # set after transition(): its locked re-read would overwrite this change
        payment.next_requery_at = next_requery_at(datetime.now(UTC), payment.requery_count)
        session.flush()
        return payment
    # PENDING (TopUpNet): accepted, the final result comes by callback
    return PaymentRepository(session).get_for_update(payment_id)


def _record(
    session: Session, payment_id: int, result: BillerResult, trigger_source: str
) -> Payment:
    """Transaction 2 of pay_bill: apply the answer; the first event wins.

    If another event already moved the payment (InvalidTransition), nothing is
    written, a warning is logged and the payment is returned as it now is.
    """
    try:
        return apply_biller_answer(session, payment_id, result, trigger_source)
    except InvalidTransition:
        session.rollback()
        logger.warning(
            "payment %s was already moved by another event; the biller answer %s is ignored",
            payment_id,
            result.outcome.value,
        )
        return PaymentRepository(session).get_for_update(payment_id)
