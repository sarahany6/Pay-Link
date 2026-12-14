"""Core payment operations: create a payment and move it between states.

Transaction ownership (same rule as the wallet service): these functions only
flush. The caller commits or rolls back, so a payment, its state change and
anything else the caller did stay in one transaction.

Every state change writes one payment_state_changes row. The row of a
transition is written in the same transaction as the payments.state update,
under the row lock taken by get_for_update, so two requests can never both
make the same move.
"""

import secrets
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.modules.payment_processing.exceptions import (
    InvalidPaymentAmount,
    PaymentNotFound,
)
from app.modules.payment_processing.idempotency import find_or_create_payment
from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.state import state_for

INITIAL_STATE = "Initiated"
REFERENCE_PREFIX = "PL-"
# The largest value a NUMERIC(12,2) column can store (10 digits before the
# point, 2 after). This is a storage limit, not a business rule: the biller's
# min/max amounts and the fraud rules are checked in other modules.
MAX_AMOUNT = Decimal("9999999999.99")


def _require_money(name: str, value: Any, *, allow_zero: bool = False) -> None:
    """Refuse a money value the database would change or reject.

    Must be a finite Decimal (never float), have at most 2 decimal places
    (NUMERIC(12,2) would silently round more), be above zero (or zero or more
    when allow_zero is set: the fee may be 0, the bill amount may not) and not
    be more than MAX_AMOUNT (the database would reject it with a raw error).
    """
    # bool is a subclass of int, but it is not a Decimal either way.
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidPaymentAmount(f"{name} must be a finite Decimal (never float)")
    # normalize() drops trailing zeros, so 100.500 is fine but 100.005 is not.
    if value.normalize().as_tuple().exponent < -2:
        raise InvalidPaymentAmount(f"{name} must have at most 2 decimal places")
    if value < 0 or (value == 0 and not allow_zero):
        raise InvalidPaymentAmount(
            f"{name} must be {'zero or more' if allow_zero else 'greater than zero'}"
        )
    if value > MAX_AMOUNT:
        raise InvalidPaymentAmount(f"{name} must not be more than {MAX_AMOUNT}")


def _new_reference() -> str:
    """Return a new reference: "PL-" plus 12 uppercase hex characters."""
    return REFERENCE_PREFIX + secrets.token_hex(6).upper()  # 6 random bytes


def _creation_source(customer_id: int, agent_id: int | None) -> str:
    """Who caused the creation: the agent at the terminal, else the customer."""
    if agent_id is not None:
        return f"agent:{agent_id}"
    return f"customer:{customer_id}"


def _write_state_change(
    session: Session,
    *,
    payment_id: int,
    from_state: str | None,
    to_state: str,
    changed_at: datetime,
    trigger_source: str,
    reason: str | None = None,
) -> None:
    """Add one payment_state_changes row and flush it.

    The only place a history row is built, so creation and transitions
    always write it the same way.
    """
    session.add(
        PaymentStateChange(
            payment_id=payment_id,
            from_state=from_state,
            to_state=to_state,
            changed_at=changed_at,
            trigger_source=trigger_source,
            reason=reason,
        )
    )
    session.flush()


def create_payment(
    session: Session,
    *,
    customer_id: int,
    idempotency_key: str,
    biller_service_id: int,
    bill_amount: Decimal,
    fee: Decimal,
    customer_inputs: dict[str, Any],
    agent_id: int | None = None,
) -> tuple[Payment, bool]:
    """Create a payment in state Initiated, or return the existing one.

    Returns (payment, created). The same (customer_id, idempotency_key) always
    gives the first payment with created=False, even if two requests race and
    even if the other fields differ; nothing new is written in that case.
    A new payment also gets its first history row (from_state NULL, Initiated).

    Raises InvalidPaymentAmount if bill_amount or fee is not a finite Decimal
    with at most 2 decimal places, if bill_amount is not above zero, if fee is
    negative, or if either is more than MAX_AMOUNT. Nothing is written then.
    """
    _require_money("bill_amount", bill_amount)
    _require_money("fee", fee, allow_zero=True)
    now = datetime.now(UTC)

    def build_payment() -> Payment:
        return Payment(
            reference=_new_reference(),
            idempotency_key=idempotency_key,
            customer_id=customer_id,
            agent_id=agent_id,
            biller_service_id=biller_service_id,
            customer_inputs=dict(customer_inputs),
            bill_amount=bill_amount,
            fee=fee,
            state=INITIAL_STATE,
            created_at=now,
        )

    payment, created = find_or_create_payment(
        PaymentRepository(session), customer_id, idempotency_key, build_payment
    )
    if created:  # a duplicate request must not write a second "created" row
        _write_state_change(
            session,
            payment_id=payment.id,
            from_state=None,
            to_state=INITIAL_STATE,
            changed_at=now,
            trigger_source=_creation_source(customer_id, agent_id),
        )
    return payment, created


def transition(
    session: Session,
    payment_id: int,
    target_state: str,
    *,
    trigger_source: str,
    reason: str | None = None,
) -> Payment:
    """Move a payment to target_state and record the move. Returns the payment.

    The payment row is locked first (SELECT ... FOR UPDATE), so the state we
    validate against is the state we then change. A second request for the
    same payment waits for the lock and then sees the new state.

    Raises PaymentNotFound, and InvalidTransition for any move the state
    machine does not allow (nothing is written in that case).
    """
    payment = PaymentRepository(session).get_for_update(payment_id)
    if payment is None:
        raise PaymentNotFound(f"payment {payment_id} not found")

    current = payment.state
    next_state = state_for(current).transition_to(target_state)  # may raise

    payment.state = next_state.name
    _write_state_change(
        session,
        payment_id=payment.id,
        from_state=current,
        to_state=next_state.name,
        changed_at=datetime.now(UTC),
        trigger_source=trigger_source,
        reason=reason,
    )
    return payment
