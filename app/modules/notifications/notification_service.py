"""Record a notification and its delivery result in the notifications table.

Transaction rule: this service only flushes; the caller commits, like the
Accounts and Wallet services. A provider failure never raises: the row simply
ends as Undelivered and the payment is not affected.
"""

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.modules.notifications.delivery import deliver
from app.modules.notifications.models import Notification
from app.modules.notifications.providers import NotificationProvider
from app.modules.notifications.retry_policy import PENDING


def send_notification(
    session: Session,
    *,
    customer_id: int,
    channel: str,
    message: str,
    recipient: str,
    provider: NotificationProvider,
    payment_id: int | None = None,
) -> Notification:
    """Store the notification, try to send it (3 attempts) and store the result."""
    notification = Notification(
        customer_id=customer_id,
        payment_id=payment_id,
        channel=channel,
        message=message,
        status=PENDING,
        attempts=0,
        created_at=datetime.now(UTC),
    )
    session.add(notification)
    session.flush()

    outcome = deliver(provider, recipient, message)
    notification.status = outcome.status
    notification.attempts = outcome.attempts
    notification.last_attempt_at = datetime.now(UTC)
    session.flush()
    return notification
