"""What the payment routes take from outside, as FastAPI dependencies.

Each function returns the real piece; tests replace them with
app.dependency_overrides. This is the one place where Payment Processing is
connected to Member 2's fraud check and Member 4's notifications.
"""

from collections.abc import Callable
from datetime import date, datetime
from functools import cache
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import User
from app.modules.biller_integration import get_adapter
from app.modules.notifications import PaymentEventPublisher, make_on_outcome
from app.modules.notifications.observers import PushObserver, SmsObserver
from app.modules.notifications.providers import FakeProvider, NotificationProvider
from app.modules.payment_processing.pay_flow import AdapterFactory, FraudCheck, OnOutcome
from app.shared.database import SessionLocal
from app.shared.events.bus import event_bus_from_env
from app.shared.events.publisher import make_event_publisher

CAIRO = ZoneInfo("Africa/Cairo")


def get_session_factory() -> Callable[[], Session]:
    """pay_bill commits more than once, so it gets a factory, not a session."""
    return SessionLocal


def get_adapter_factory() -> AdapterFactory:
    return get_adapter


def get_fraud_check() -> FraudCheck:
    """Member 2's fraud check.

    Imported here, not at the top: fraud_service imports pay_flow, so a
    top-level import would make the two modules depend on each other at import
    time. fraud_checks/__init__.py does not export FraudService yet.
    """
    from app.modules.fraud_checks.services.fraud_service import FraudService

    return FraudService().check_payment


def get_today() -> date:
    """Fee rules are dated in Cairo time."""
    return datetime.now(CAIRO).date()


def phone_number_lookup(session_factory: Callable[[], Session]) -> Callable[[int], str]:
    """recipient_for for the observers: the customer's phone number.

    It opens its own short session, because on_outcome runs after pay_bill has
    closed its sessions. Raises LookupError for an unknown user (the publisher
    logs it; the payment is never affected).
    """

    def recipient_for(customer_id: int) -> str:
        with session_factory() as session:
            phone = session.scalar(select(User.phone_number).where(User.id == customer_id))
        if phone is None:
            raise LookupError(f"user {customer_id} was not found")
        return phone

    return recipient_for


def build_on_outcome(
    *,
    provider: NotificationProvider,
    recipient_for: Callable[[int], str],
    session_factory: Callable[[], Session] | None = None,
) -> OnOutcome:
    """Notifications' publisher with an SMS and a Push observer, behind make_on_outcome."""
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(provider, recipient_for, session_factory))
    publisher.subscribe(PushObserver(provider, recipient_for, session_factory))
    return make_on_outcome(publisher)


@cache
def get_on_outcome() -> OnOutcome:
    """Built once and shared by the pay route and the TopUpNet callbacks (main.py).

    With REDIS_URL set, outcomes are published as events and the
    notifications worker (app/worker.py) sends the messages; the direct path is
    only the fallback for a broker that is down. Without it, the app sends them
    itself. FakeProvider is the only provider Notifications has; a real SMS or
    push sender replaces it here and in app/worker.py. Both paths save every
    notification in the notifications table, each in its own SessionLocal
    session, never in the payment's transaction.
    """
    direct = build_on_outcome(
        provider=FakeProvider(),
        recipient_for=phone_number_lookup(SessionLocal),
        session_factory=SessionLocal,
    )
    bus = event_bus_from_env()
    return direct if bus is None else make_event_publisher(bus, fallback=direct)
