"""PayLink's business day is the Cairo calendar day (summer time included).

One definition for every module that turns a date into a time range:
Reconciliation (a settlement file's business date) and the admin daily
totals use the same day rule, so their numbers always cover the same payments.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")


def cairo_day_bounds(day: date) -> tuple[datetime, datetime]:
    """[start, end) of the Cairo day: 00:00 that day up to 00:00 the next day."""
    start = datetime.combine(day, time.min, tzinfo=CAIRO)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=CAIRO)
    return start, end
