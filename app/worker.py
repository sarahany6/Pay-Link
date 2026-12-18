"""The event consumers, each run as its own process.

    python -m app.worker notifications
    python -m app.worker reconciliation

Like app/scheduler.py it lives at app level, because it connects modules.
"""

import logging
import os
import signal
import sys
import threading
from collections.abc import Callable

from sqlalchemy.orm import Session

# Importing every module registers all tables, so foreign keys resolve.
import app.modules.accounts_wallet
import app.modules.biller_catalog
import app.modules.fees_commissions
import app.modules.fraud_checks
import app.modules.notifications
import app.modules.payment_processing  # noqa: F401
from app.modules.notifications import PaymentEventPublisher, PaymentOutcomeEvent
from app.modules.notifications.observers import PushObserver, SmsObserver
from app.modules.notifications.providers import FakeProvider
from app.modules.payment_processing import notify_safely
from app.modules.payment_processing.routes.dependencies import phone_number_lookup
from app.modules.reconciliation import reconcile
from app.shared.database import SessionLocal
from app.shared.events import (
    PaymentCompleted,
    PaymentFailed,
    PaymentUnknown,
    SettlementFileReceived,
)
from app.shared.events.bus import RedisEventBus, redis_client
from app.shared.events.consumer import RedisStreamConsumer
from app.shared.events.events import PAYMENTS_STREAM, SETTLEMENTS_STREAM
from app.shared.events.idempotency import Handler
from app.shared.events.publisher import make_event_publisher

OUTCOME_OF_EVENT = {
    PaymentCompleted: "Completed",
    PaymentFailed: "Failed",
    PaymentUnknown: "Unknown",
}


logger = logging.getLogger(__name__)


def notification_handler(publisher: PaymentEventPublisher) -> Handler:
    """Give a payment event to the SMS and Push observers."""

    def handle(session: Session, event) -> None:
        logger.info("%s for payment %s: notifying", event.event_type, event.reference)
        publisher.publish(
            PaymentOutcomeEvent(
                payment_id=event.payment_id,
                customer_id=event.customer_id,
                outcome=OUTCOME_OF_EVENT[type(event)],
                reference=event.reference,
                amount=event.amount,
                reason=event.reason,
            )
        )

    return handle


def reconciliation_handler(on_outcome: Callable) -> Handler:
    """Reconcile the uploaded file; announce what it resolved after the commit."""

    def handle(session: Session, event: SettlementFileReceived):
        resolved: list = []
        reconcile(session, event.settlement_file_id, resolved=resolved)

        def announce() -> None:
            for outcome in resolved:
                notify_safely(on_outcome, outcome)

        return announce

    return handle


def build_consumer(role: str, client, session_factory) -> RedisStreamConsumer:
    if role == "notifications":
        publisher = PaymentEventPublisher()
        provider = FakeProvider()
        recipient_for = phone_number_lookup(session_factory)
        publisher.subscribe(SmsObserver(provider, recipient_for, session_factory))
        publisher.subscribe(PushObserver(provider, recipient_for, session_factory))
        stream, handler = PAYMENTS_STREAM, notification_handler(publisher)
    elif role == "reconciliation":
        on_outcome = make_event_publisher(RedisEventBus(client))
        stream, handler = SETTLEMENTS_STREAM, reconciliation_handler(on_outcome)
    else:
        raise ValueError(f"unknown worker {role!r}")
    return RedisStreamConsumer(
        client, stream=stream, group=role, handler=handler, session_factory=session_factory
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    consumer = build_consumer(sys.argv[1], redis_client(os.environ["REDIS_URL"]), SessionLocal)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    logger.info("%s worker started", sys.argv[1])
    consumer.run_forever(stop)


if __name__ == "__main__":
    main()
