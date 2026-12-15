"""Notifications module: customer notifications and their delivery status.

Public interface: the model, the payment outcome event and the publisher that
Payment Processing uses to announce outcomes.
"""

from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.models import Notification
from app.modules.notifications.publisher import PaymentEventPublisher

__all__ = [
    "Notification",
    "PaymentEventPublisher",
    "PaymentOutcomeEvent",
]
