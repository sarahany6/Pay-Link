from decimal import Decimal
from types import SimpleNamespace

from app.modules.notifications.observers import PushObserver, SmsObserver
from app.modules.notifications.outcome_bridge import event_from_outcome, make_on_outcome
from app.modules.notifications.providers import FakeProvider
from app.modules.notifications.publisher import PaymentEventPublisher

REFUSAL = "The payment amount is higher than the bill"


def make_outcome(state="Completed", reason=None):
    return SimpleNamespace(
        payment_id=7,
        customer_id=3,
        reference="PAY-007",
        state=state,
        status_reason=reason,
        bill_amount=Decimal("350.00"),
    )


def phone_of(customer_id):
    return "01000000000"


def test_completed_payment_becomes_a_completed_event():
    event = event_from_outcome(make_outcome("Completed"))

    assert event.outcome == "Completed"
    assert event.reference == "PAY-007"
    assert event.amount == Decimal("350.00")
    assert event.reason is None


def test_refunded_payment_is_told_as_failed_with_its_reason():
    event = event_from_outcome(make_outcome("Refunded", REFUSAL))

    assert event.outcome == "Failed"
    assert event.reason == REFUSAL


def test_unknown_payment_becomes_an_unknown_event():
    event = event_from_outcome(make_outcome("Unknown", "no answer"))

    assert event.outcome == "Unknown"
    assert event.reason is None


def test_states_that_are_not_announced_give_no_event():
    assert event_from_outcome(make_outcome("Rejected", "insufficient funds")) is None
    assert event_from_outcome(make_outcome("SentToBiller")) is None


def test_failed_payment_sends_an_sms_with_the_reason():
    sms = FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(sms, phone_of))
    on_outcome = make_on_outcome(publisher)

    on_outcome(make_outcome("Refunded", REFUSAL))

    assert len(sms.sent) == 1
    assert REFUSAL in sms.sent[0][1]


def test_rejected_payment_sends_nothing():
    sms = FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(sms, phone_of))

    make_on_outcome(publisher)(make_outcome("Rejected", "insufficient funds"))

    assert sms.sent == []


def test_sms_down_does_not_stop_the_push_or_raise():
    sms, push = FakeProvider(is_down=True), FakeProvider()
    publisher = PaymentEventPublisher()
    publisher.subscribe(SmsObserver(sms, phone_of))
    publisher.subscribe(PushObserver(push, phone_of))

    make_on_outcome(publisher)(make_outcome("Completed"))

    assert len(push.sent) == 1
