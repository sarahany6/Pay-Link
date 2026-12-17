"""Events, the publisher behind on_outcome, and the app's wiring (no database)."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.shared.events import PaymentCompleted, PaymentFailed, event_from_json
from app.shared.events.bus import InMemoryEventBus
from app.shared.events.publisher import make_event_publisher


def outcome(state, reason=None):
    return SimpleNamespace(
        payment_id=1,
        reference="PL-1",
        customer_id=2,
        bill_amount=Decimal("350.00"),
        status_reason=reason,
        state=state,
    )


@pytest.mark.parametrize(
    "state, expected",
    [
        ("Completed", "PaymentCompleted"),
        ("Refunded", "PaymentFailed"),
        ("Unknown", "PaymentUnknown"),
    ],
)
def test_an_outcome_is_published_as_its_event(state, expected):
    bus = InMemoryEventBus()
    make_event_publisher(bus)(outcome(state))
    assert [event.event_type for event in bus.published] == [expected]


def test_a_rejected_payment_publishes_nothing():
    bus = InMemoryEventBus()
    make_event_publisher(bus)(outcome("Rejected", "insufficient funds"))
    assert bus.published == []


def test_json_keeps_money_exact_and_the_same_id():
    event = PaymentFailed(1, "PL-1", 2, Decimal("350.00"), "refused")
    copy = event_from_json(event.to_json())
    assert copy == event
    assert str(copy.amount) == "350.00"
    assert copy.event_id == event.event_id
    assert event.event_id != PaymentCompleted(1, "PL-1", 2, Decimal("350.00")).event_id


def test_a_dead_broker_falls_back_to_direct_notification():
    class DeadBus:
        def publish(self, event):
            raise ConnectionError("down")

    told = []
    make_event_publisher(DeadBus(), fallback=told.append)(outcome("Completed"))
    assert [o.reference for o in told] == ["PL-1"]
