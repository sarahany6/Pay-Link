from decimal import Decimal

from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.observers import PushObserver, SmsObserver
from app.modules.notifications.providers import FakeProvider
from app.modules.notifications.publisher import PaymentEventPublisher
from app.modules.notifications.tests.fakes import FakeSessionFactory


def make_event(outcome="Completed", reason=None):
    return PaymentOutcomeEvent(
        payment_id=1,
        customer_id=1,
        outcome=outcome,
        reference="PAY-001",
        amount=Decimal("352.50"),
        reason=reason,
    )


def phone_of(customer_id):
    return "01000000000"


def test_completed_payment_sends_sms_and_push():
    sms, push = FakeProvider(), FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(sms, phone_of))
    publisher.subscribe(PushObserver(push, phone_of))

    publisher.publish(make_event())

    assert len(sms.sent) == 1
    assert len(push.sent) == 1
    assert "PAY-001" in sms.sent[0][1]


def test_failed_payment_message_has_the_reason():
    sms = FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(sms, phone_of))

    publisher.publish(make_event("Failed", reason="Biller refused the payment"))

    assert "Biller refused the payment" in sms.sent[0][1]


def test_sms_provider_down_does_not_break_push_or_the_caller():
    sms, push = FakeProvider(is_down=True), FakeProvider()
    sms_observer = SmsObserver(sms, phone_of)
    publisher = PaymentEventPublisher()
    publisher.subscribe(sms_observer)
    publisher.subscribe(PushObserver(push, phone_of))

    publisher.publish(make_event())  # must not raise

    assert sms.sent == []
    assert len(push.sent) == 1
    assert sms_observer.results[0].status == "Undelivered"
    assert sms_observer.results[0].attempts == 3


def test_observer_that_crashes_does_not_stop_the_others():
    class BrokenObserver:
        def update(self, event):
            raise RuntimeError("boom")

    push = FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(BrokenObserver())
    publisher.subscribe(PushObserver(push, phone_of))

    publisher.publish(make_event())

    assert len(push.sent) == 1


def test_outcomes_without_a_message_are_ignored():
    sms = FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(sms, phone_of))

    publisher.publish(make_event("Initiated"))

    assert sms.sent == []


# ---- with a session factory: every result is saved in the notifications table ----


def test_with_a_session_factory_the_sms_result_is_saved_and_committed():
    factory = FakeSessionFactory()
    observer = SmsObserver(FakeProvider(is_down=True), phone_of, session_factory=factory)

    observer.update(make_event())

    assert len(factory.sessions) == 1  # one short session for this message
    [row] = factory.saved
    assert (row.channel, row.status, row.attempts) == ("SMS", "Undelivered", 3)
    assert (row.payment_id, row.customer_id) == (1, 1)
    assert "PAY-001" in row.message


def test_with_a_session_factory_a_sent_push_is_saved_as_sent():
    factory = FakeSessionFactory()
    observer = PushObserver(FakeProvider(), phone_of, session_factory=factory)

    observer.update(make_event())

    [row] = factory.saved
    assert (row.channel, row.status, row.attempts) == ("Push", "Sent", 1)


def test_with_a_session_factory_nothing_is_kept_in_memory():
    """In the worker the observer lives for days, so a list would grow forever."""
    observer = SmsObserver(FakeProvider(), phone_of, session_factory=FakeSessionFactory())

    observer.update(make_event())

    assert observer.results == []


def test_with_a_session_factory_an_ignored_outcome_opens_no_session():
    factory = FakeSessionFactory()
    observer = SmsObserver(FakeProvider(), phone_of, session_factory=factory)

    observer.update(make_event("Initiated"))

    assert factory.sessions == []
