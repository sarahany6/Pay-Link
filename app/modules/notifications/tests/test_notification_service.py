from app.modules.notifications.models import Notification
from app.modules.notifications.notification_service import send_notification
from app.modules.notifications.providers import FakeProvider


def send(session, customer, provider):
    return send_notification(
        session,
        customer_id=customer.id,
        channel="SMS",
        message="hello",
        recipient="01000000000",
        provider=provider,
    )


def test_sent_notification_is_stored(session, customer):
    provider = FakeProvider()

    notification = send(session, customer, provider)

    stored = session.get(Notification, notification.id)
    assert (stored.status, stored.attempts) == ("Sent", 1)
    assert stored.last_attempt_at is not None
    assert len(provider.sent) == 1


def test_provider_down_is_stored_as_undelivered(session, customer):
    provider = FakeProvider(is_down=True)

    notification = send(session, customer, provider)  # must not raise

    stored = session.get(Notification, notification.id)
    assert (stored.status, stored.attempts) == ("Undelivered", 3)
    assert provider.sent == []
