from decimal import Decimal

import pytest

from app.modules.notifications.events import PaymentOutcomeEvent
from app.modules.notifications.templates import render_message


def make_event(outcome, reason=None):
    return PaymentOutcomeEvent(
        payment_id=1,
        customer_id=1,
        outcome=outcome,
        reference="PAY-001",
        amount=Decimal("352.50"),
        reason=reason,
    )


def test_completed_message_has_reference_and_amount():
    message = render_message(make_event("Completed"))
    assert "PAY-001" in message
    assert "352.50" in message


def test_failed_message_states_the_reason():
    message = render_message(make_event("Failed", reason="Biller refused the payment"))
    assert "Biller refused the payment" in message


def test_unknown_message_says_it_is_being_processed():
    message = render_message(make_event("Unknown"))
    assert "processing" in message.lower()


def test_unsupported_outcome_is_rejected():
    with pytest.raises(ValueError):
        render_message(make_event("Initiated"))
        