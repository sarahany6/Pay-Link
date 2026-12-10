"""Retry policy for failed notifications. Pure logic: no database access.

notifications.attempts counts every send attempt (the ERD caps it at 3). A
notification that fails on the last allowed attempt becomes Undelivered
(the ERD requires attempts = 3 for Undelivered). Failures never change the
payment state.
"""

from dataclasses import dataclass

from app.config import RULES

PENDING = "Pending"
SENT = "Sent"
UNDELIVERED = "Undelivered"


@dataclass(frozen=True)
class AttemptOutcome:
    status: str
    attempts: int


def record_attempt(
    attempts: int,
    succeeded: bool,
    max_attempts: int = RULES.notification_max_attempts,
) -> AttemptOutcome:
    """New status and attempt count after one more send attempt."""
    if attempts < 0:
        raise ValueError("attempts cannot be negative")
    if attempts >= max_attempts:
        raise ValueError("no attempts left for this notification")
    attempts += 1
    if succeeded:
        return AttemptOutcome(SENT, attempts)
    if attempts >= max_attempts:
        return AttemptOutcome(UNDELIVERED, attempts)
    return AttemptOutcome(PENDING, attempts)
