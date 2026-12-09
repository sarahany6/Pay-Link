"""Biller timeout and Unknown-payment re-queries (FR-13, US-13, US-30)."""

from datetime import datetime, timedelta

import pytest

from app.config import RULES
from app.modules.payment_processing.retry_schedule import next_requery_at

UNKNOWN_SINCE = datetime(2026, 12, 15, 12, 0, 0)


def test_live_biller_timeout_is_10_seconds():
    assert RULES.biller_timeout_seconds == 10


@pytest.mark.parametrize(("done", "minutes"), [(0, 1), (1, 5), (2, 15)])
def test_requeries_are_due_after_1_5_and_15_minutes(done, minutes):
    assert next_requery_at(UNKNOWN_SINCE, done) == UNKNOWN_SINCE + timedelta(
        minutes=minutes
    )


@pytest.mark.parametrize("done", [3, 4, 10])
def test_after_three_requeries_the_payment_waits_for_reconciliation(done):
    assert next_requery_at(UNKNOWN_SINCE, done) is None


def test_requery_count_cannot_be_negative():
    with pytest.raises(ValueError, match="negative"):
        next_requery_at(UNKNOWN_SINCE, -1)


def test_schedule_comes_from_configuration():
    assert next_requery_at(UNKNOWN_SINCE, 1, delays_minutes=(2, 7)) == (
        UNKNOWN_SINCE + timedelta(minutes=7)
    )
    assert next_requery_at(UNKNOWN_SINCE, 2, delays_minutes=(2, 7)) is None
    
