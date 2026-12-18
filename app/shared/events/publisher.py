"""The publisher that plugs into Payment Processing's on_outcome hook.

The outcome is read by attribute only, so shared code imports no module.
"""

import logging
from collections.abc import Callable

from app.shared.events.bus import EventBus
from app.shared.events.events import PaymentCompleted, PaymentFailed, PaymentUnknown

logger = logging.getLogger(__name__)

# A failed payment ends in Refunded. Other states (Rejected, SentToBiller) are
# not announced, the same rule Notifications used before.
EVENT_OF_STATE = {
    "Completed": PaymentCompleted,
    "Failed": PaymentFailed,
    "Refunded": PaymentFailed,
    "Unknown": PaymentUnknown,
}


def make_event_publisher(
    bus: EventBus, *, fallback: Callable[[object], None] | None = None
) -> Callable[[object], None]:
    """Return an on_outcome that publishes. If the broker refuses, call fallback."""

    def on_outcome(outcome) -> None:
        event_class = EVENT_OF_STATE.get(outcome.state)
        if event_class is None:
            return
        event = event_class(
            payment_id=outcome.payment_id,
            reference=outcome.reference,
            customer_id=outcome.customer_id,
            amount=outcome.bill_amount,
            reason=outcome.status_reason if event_class is PaymentFailed else None,
        )
        try:
            bus.publish(event)
        except Exception:
            logger.exception("could not publish %s for %s", event.event_type, outcome.reference)
            if fallback is not None:
                fallback(outcome)

    return on_outcome
