"""Failed notifications are tried 3 times, then marked Undelivered
(FR-23, US-23, US-33). The ERD caps notifications.attempts at 3."""

import pytest

from app.config import RULES
from app.modules.notifications.retry_policy import (
    PENDING,
    SENT,
    UNDELIVERED,
    record_attempt,
)


def test_three_attempts_are_allowed():
    assert RULES.notification_max_attempts == 3


def test_three_failures_end_as_undelivered():
    first = record_attempt(0, succeeded=False)
    assert (first.status, first.attempts) == (PENDING, 1)
    second = record_attempt(first.attempts, succeeded=False)
    assert (second.status, second.attempts) == (PENDING, 2)
    third = record_attempt(second.attempts, succeeded=False)
    assert (third.status, third.attempts) == (UNDELIVERED, 3)


@pytest.mark.parametrize("before", [0, 1, 2])
def test_success_on_any_attempt_is_sent(before):
    outcome = record_attempt(before, succeeded=True)
    assert (outcome.status, outcome.attempts) == (SENT, before + 1)


def test_no_attempts_left_after_three():
    with pytest.raises(ValueError, match="no attempts left"):
        record_attempt(3, succeeded=False)
    with pytest.raises(ValueError, match="no attempts left"):
        record_attempt(3, succeeded=True)


def test_attempts_cannot_be_negative():
    with pytest.raises(ValueError, match="negative"):
        record_attempt(-1, succeeded=False)


def test_max_attempts_comes_from_configuration():
    assert record_attempt(1, succeeded=False, max_attempts=2).status == UNDELIVERED
    assert record_attempt(1, succeeded=False, max_attempts=5).status == PENDING


def test_result_never_breaks_the_erd_check_rules():
    # CHECK (attempts BETWEEN 0 AND 3) and CHECK (status <> 'Undelivered' OR attempts = 3)
    attempts, status = 0, PENDING
    while status == PENDING:
        outcome = record_attempt(attempts, succeeded=False)
        attempts, status = outcome.attempts, outcome.status
        assert 0 <= attempts <= 3
        assert status != UNDELIVERED or attempts == 3
        
