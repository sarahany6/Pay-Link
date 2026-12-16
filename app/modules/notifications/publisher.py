"""The publisher (the Subject of the Observer pattern).

Payment Processing publishes an event; every subscribed observer hears it. A
failing observer is logged and skipped: it can never stop the other observers
or change the payment.
"""

import logging

from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.observers import PaymentObserver

logger = logging.getLogger(__name__)


class PaymentEventPublisher:
    def __init__(self) -> None:
        self._observers: list[PaymentObserver] = []

    def subscribe(self, observer: PaymentObserver) -> None:
        self._observers.append(observer)

    def publish(self, event: PaymentOutcomeEvent) -> None:
        for observer in self._observers:
            try:
                observer.update(event)
            except Exception:
                logger.exception("notification observer failed")
