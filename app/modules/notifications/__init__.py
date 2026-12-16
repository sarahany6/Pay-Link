"""Notifications module: customer notifications and their delivery status.

Public interface: the model, the payment outcome event, the publisher and
make_on_outcome, which connects Payment Processing's on_outcome to the
publisher.
"""

from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.models import Notification
from app.modules.notifications.outcome_bridge import make_on_outcome
from app.modules.notifications.publisher import PaymentEventPublisher

__all__ = [
    "Notification",
    "PaymentEventPublisher",
    "PaymentOutcomeEvent",
    "make_on_outcome",
]
