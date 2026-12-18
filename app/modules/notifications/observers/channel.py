"""One observer per channel: it turns an event into a message and sends it."""

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.modules.notifications.delivery import deliver
from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.notification_service import send_notification
from app.modules.notifications.providers import NotificationProvider
from app.modules.notifications.retry_policy import AttemptOutcome
from app.modules.notifications.templates import render_message

# Outcomes the customer is told about. Other outcomes are ignored.
NOTIFIED_OUTCOMES = ("Completed", "Failed", "Unknown")


class ChannelObserver:
    channel = ""

    def __init__(
        self,
        provider: NotificationProvider,
        recipient_for: Callable[[int], str],
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self._provider = provider
        self._recipient_for = recipient_for
        self._session_factory = session_factory
        self.results: list[AttemptOutcome] = []

    def update(self, event: PaymentOutcomeEvent) -> None:
        if event.outcome not in NOTIFIED_OUTCOMES:
            return
        message = render_message(event)
        recipient = self._recipient_for(event.customer_id)
        if self._session_factory is None:
            self.results.append(deliver(self._provider, recipient, message))
            return
        with self._session_factory() as session:
            send_notification(
                session,
                customer_id=event.customer_id,
                channel=self.channel,
                message=message,
                recipient=recipient,
                provider=self._provider,
                payment_id=event.payment_id,
            )
            session.commit()
