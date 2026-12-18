"""apply_velocity_block: saves the block, never commits."""

from datetime import UTC, datetime, timedelta

import pytest
from app.modules.accounts_wallet.services import apply_velocity_block
from app.modules.accounts_wallet.services.velocity_block_service import (
    UserNotFound,
)


def test_apply_velocity_block_sets_status_and_velocity_fields(session, customer):
    until = datetime.now(UTC) + timedelta(minutes=10)

    apply_velocity_block(session, customer.id, until, "too many payments")

    session.expire(customer)
    assert customer.status == "Blocked"
    assert customer.velocity_blocked_until == until
    assert customer.velocity_block_reason == "too many payments"
    assert customer.blocked_until is None
    assert customer.block_reason is None


def test_apply_velocity_block_keeps_a_manual_block(session, customer):
    manual_until = datetime.now(UTC) + timedelta(hours=1)
    customer.status = "Blocked"
    customer.blocked_until = manual_until
    customer.block_reason = "support block"
    session.flush()
    until = datetime.now(UTC) + timedelta(minutes=10)

    apply_velocity_block(session, customer.id, until, "too many payments")

    session.expire(customer)
    assert customer.blocked_until == manual_until
    assert customer.block_reason == "support block"
    assert customer.velocity_blocked_until == until


def test_apply_velocity_block_rejects_naive_datetime(session, customer):
    with pytest.raises(ValueError, match="timezone-aware"):
        apply_velocity_block(
            session, customer.id, datetime(2026, 12, 18, 12, 0), "x"
        )


def test_apply_velocity_block_raises_for_missing_user(session):
    with pytest.raises(UserNotFound):
        apply_velocity_block(session, 999999, datetime.now(UTC), "x")
