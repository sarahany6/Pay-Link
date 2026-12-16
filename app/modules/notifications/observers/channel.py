"""One observer per channel: it turns an event into a message and sends it."""

from collections.abc import Callable

from app.modules.notifications.delivery import deliver
from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.providers import NotificationProvider
from app.modules.notifications.retry_policy import AttemptOutcome
from app.modules.notifications.templates import render_message

# Outcomes the customer is told about. Other outcomes are ignored.
NOTIFIED_OUTCOMES = ("Completed", "Failed", "Unknown")


class ChannelObserver:
    channel = ""

    def __init__(
        self, provider: NotificationProvider, recipient_for: Callable[[int], str]
    ) -> None:
        self._provider = provider
        self._recipient_for = recipient_for
        self.results: list[AttemptOutcome] = []

    def update(self, event: PaymentOutcomeEvent) -> None:
        if event.outcome not in NOTIFIED_OUTCOMES:
            return
        message = render_message(event)
        recipient = self._recipient_for(event.customer_id)
        self.results.append(deliver(self._provider, recipient, message))
