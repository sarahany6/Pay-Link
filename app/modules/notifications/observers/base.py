"""The observer interface: anything that wants to hear about payment outcomes."""

from typing import Protocol

from app.modules.notifications.events import PaymentOutcomeEvent


class PaymentObserver(Protocol):
    def update(self, event: PaymentOutcomeEvent) -> None:
        """Called by the publisher for every payment outcome event."""
