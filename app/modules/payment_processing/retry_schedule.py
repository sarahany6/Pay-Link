"""Re-query schedule for payments stuck in Unknown. Pure logic: no database
access.

Delays come from the configuration (1, 5 and 15 minutes). They are counted from
the moment the payment became Unknown. After the last re-query the payment
waits for reconciliation and is never refunded automatically.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta

from app.config import RULES


def next_requery_at(
    unknown_since: datetime,
    requery_count: int,
    delays_minutes: Sequence[int] = RULES.requery_delays_minutes,
) -> datetime | None:
    """When the next re-query is due, or None when all re-queries were used.

    requery_count is how many re-queries were already done (payments.requery_count).
    """
    if requery_count < 0:
        raise ValueError("requery_count cannot be negative")
    if requery_count >= len(delays_minutes):
        return None
    return unknown_since + timedelta(minutes=delays_minutes[requery_count])
