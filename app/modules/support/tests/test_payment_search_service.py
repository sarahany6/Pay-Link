from decimal import Decimal

import pytest
from sqlalchemy import select

from app.modules.payment_processing.models import PaymentStateChange
from app.modules.support.services.exceptions import (
    InvalidSupportEmployee,
    PaymentNotFound,
)
from app.modules.support.services.payment_search_service import (
    get_payment_by_reference,
)


def test_search_returns_payment_and_chronological_state_history(
    session, support, payment_with_history
):
    payment, history = get_payment_by_reference(
        session,
        actor=support,
        reference=payment_with_history.reference,
    )

    assert payment.id == payment_with_history.id
    assert payment.reference == payment_with_history.reference
    assert payment.bill_amount == Decimal("100.00")
    assert payment.fee == Decimal("2.50")
    assert [change.to_state for change in history] == [
        "Initiated",
        "FundsHeld",
        "Completed",
    ]
    assert [change.changed_at for change in history] == sorted(
        change.changed_at for change in history
    )
    assert history[0].from_state is None
    assert history[0].reason is None
    assert history[1].reason is None


def test_search_uses_an_exact_reference_and_reports_unknown_payments(
    session, support, payment_with_history
):
    with pytest.raises(PaymentNotFound):
        get_payment_by_reference(
            session,
            actor=support,
            reference=payment_with_history.reference.lower(),
        )


def test_search_requires_an_active_support_employee(
    session, blocked_support, payment_with_history
):
    with pytest.raises(InvalidSupportEmployee):
        get_payment_by_reference(
            session,
            actor=blocked_support,
            reference=payment_with_history.reference,
        )


def test_search_does_not_change_payment_or_history(
    session, support, payment_with_history
):
    original_state = payment_with_history.state
    original_history = session.scalars(
        select(PaymentStateChange)
        .where(PaymentStateChange.payment_id == payment_with_history.id)
        .order_by(PaymentStateChange.changed_at, PaymentStateChange.id)
    ).all()
    original_values = [
        (
            change.id,
            change.from_state,
            change.to_state,
            change.changed_at,
            change.trigger_source,
            change.reason,
        )
        for change in original_history
    ]

    get_payment_by_reference(
        session,
        actor=support,
        reference=payment_with_history.reference,
    )

    session.refresh(payment_with_history)
    after_history = session.scalars(
        select(PaymentStateChange)
        .where(PaymentStateChange.payment_id == payment_with_history.id)
        .order_by(PaymentStateChange.changed_at, PaymentStateChange.id)
    ).all()
    after_values = [
        (
            change.id,
            change.from_state,
            change.to_state,
            change.changed_at,
            change.trigger_source,
            change.reason,
        )
        for change in after_history
    ]

    assert payment_with_history.state == original_state
    assert after_values == original_values
