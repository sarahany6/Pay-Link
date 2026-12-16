"""Send one message with retries. Pure logic: no database access.

A provider failure never reaches the caller, because a notification problem
must never change a payment. The result says how the delivery ended.
"""

from app.modules.notifications.providers import NotificationProvider, ProviderError
from app.modules.notifications.retry_policy import (
    PENDING,
    AttemptOutcome,
    record_attempt,
)


def deliver(
    provider: NotificationProvider, recipient: str, message: str
) -> AttemptOutcome:
    """Try to send until it is Sent or all attempts are used (Undelivered)."""
    outcome = AttemptOutcome(PENDING, 0)
    while outcome.status == PENDING:
        try:
            provider.send(recipient, message)
            succeeded = True
        except ProviderError:
            succeeded = False
        outcome = record_attempt(outcome.attempts, succeeded)
    return outcome
