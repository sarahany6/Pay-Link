"""Bridge from Payment Processing to Notifications.

Payment Processing calls on_outcome(outcome) with a frozen copy of the payment.
make_on_outcome turns that copy into a PaymentOutcomeEvent and gives it to the
publisher. A payment that failed ends in the state Refunded (Failed, then the
hold is released), so Refunded is told to the customer as Failed, with the
reason Payment Processing kept in status_reason.

The outcome is read by attribute only, so this module does not import Payment
Processing.
"""

from collections.abc import Callable

from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.publisher import PaymentEventPublisher

# Payment state -> outcome told to the customer. Other states (Rejected,
# SentToBiller, ...) are not announced.
OUTCOME_OF_STATE = {
    "Completed": "Completed",
    "Failed": "Failed",
    "Refunded": "Failed",
    "Unknown": "Unknown",
}


def event_from_outcome(outcome) -> PaymentOutcomeEvent | None:
    """Return the event for a payment outcome, or None if nobody is told."""
    name = OUTCOME_OF_STATE.get(outcome.state)
    if name is None:
        return None
    return PaymentOutcomeEvent(
        payment_id=outcome.payment_id,
        customer_id=outcome.customer_id,
        outcome=name,
        reference=outcome.reference,
        amount=outcome.bill_amount,
        reason=outcome.status_reason if name == "Failed" else None,
    )


def make_on_outcome(publisher: PaymentEventPublisher) -> Callable[[object], None]:
    """Return the on_outcome function to pass to pay_bill and the callbacks."""

    def on_outcome(outcome) -> None:
        event = event_from_outcome(outcome)
        if event is not None:
            publisher.publish(event)

    return on_outcome
