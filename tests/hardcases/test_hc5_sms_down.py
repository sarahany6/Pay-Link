"""Hard case 5: the SMS provider is down when a payment completes.

Required outcome: the payment still completes, the SMS is retried 3 times, then
marked Undelivered. The test goes through the payment API with the real
notification wiring (build_on_outcome) and a provider that is always down.

Both notifications (SMS and Push) are saved in the notifications table. The
observers use the test's session_factory (savepoints on the test connection),
so the rows are visible here and are rolled back after the test.
"""

from sqlalchemy import select

from app.modules.notifications.models import Notification
from app.modules.notifications.providers import FakeProvider
from app.modules.payment_processing import Payment
from app.modules.payment_processing.routes.dependencies import build_on_outcome, get_on_outcome
from app.modules.payment_processing.tests.routes.support import D, balances, pay_body


def make_down_provider():
    """A provider that is down and counts every send attempt."""
    attempts = []
    provider = FakeProvider(is_down=True)
    real_send = provider.send

    def counting_send(recipient, message):
        attempts.append(recipient)
        real_send(recipient, message)

    provider.send = counting_send
    return provider, attempts


def test_hc5_sms_down_the_payment_completes_and_both_notifications_are_saved_as_undelivered(
    session, session_factory, make_client, customer, wallet, meter_service
):
    provider, attempts = make_down_provider()
    client = make_client(customer)
    client.app.dependency_overrides[get_on_outcome] = lambda: build_on_outcome(
        provider=provider,
        recipient_for=lambda customer_id: customer.phone_number,
        session_factory=session_factory,
    )

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 201
    assert response.json()["state"] == "Completed"
    assert balances(session, wallet) == (D("500.00") - D("352.50"), D("0.00"))
    assert provider.sent == []  # nothing was delivered
    assert len(attempts) == 6  # 3 attempts for the SMS and 3 for the push

    payment_id = session.scalar(
        select(Payment.id).where(Payment.reference == response.json()["reference"])
    )
    rows = session.scalars(
        select(Notification).where(Notification.payment_id == payment_id)
    ).all()
    assert sorted((n.channel, n.status, n.attempts) for n in rows) == [
        ("Push", "Undelivered", 3),
        ("SMS", "Undelivered", 3),
    ]
    assert {n.customer_id for n in rows} == {customer.id}
