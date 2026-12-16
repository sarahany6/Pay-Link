"""Business rules from the PayLink brief, in one place (no hardcoded numbers in
the logic).

How these values are used:
- Limits, fees, commission rate and the velocity rule are also stored in the
  database (verification_levels, fee_rules, fraud_rules) so an admin can edit
  them without a redeploy (FR-24). The values here are the defaults used to
  seed those tables, and the fallback for the commission rate.
- Biller timeout, re-query schedule, scheduler timings and notification
  attempts are runtime settings that have no table; the code reads them from
  here.

All money values are Decimal, never float. Percentages use the ERD convention
(1.50 means 1.5%).
"""

from dataclasses import dataclass
from datetime import time
from decimal import Decimal


@dataclass(frozen=True)
class BusinessRules:
    # Daily payment limit per verification level (EGP)
    basic_daily_limit: Decimal = Decimal("5000.00")
    verified_daily_limit: Decimal = Decimal("30000.00")

    # Single payment limits (EGP)
    min_single_payment: Decimal = Decimal("5.00")
    max_single_payment: Decimal = Decimal("10000.00")

    # Fees (EGP, or percent where named percentage)
    electricity_water_fee: Decimal = Decimal("2.50")
    mobile_fee_percentage: Decimal = Decimal("1.50")
    mobile_fee_minimum: Decimal = Decimal("1.00")
    internet_fee_threshold: Decimal = Decimal("200.00")  # up to and including
    internet_fee_low: Decimal = Decimal("2.00")
    internet_fee_high: Decimal = Decimal("4.00")
    promotion_fee: Decimal = Decimal("0.00")

    # Agent commission: percent of the service fee
    agent_commission_rate: Decimal = Decimal("40.00")

    # Velocity rule: more than max_payments in window_seconds blocks the account
    velocity_max_payments: int = 5
    velocity_window_seconds: int = 60
    velocity_block_minutes: int = 10

    # Biller calls
    biller_timeout_seconds: int = 10
    # A payment in Unknown is re-queried this many minutes after it became
    # Unknown (1st, 2nd and 3rd re-query), then waits for reconciliation.
    requery_delays_minutes: tuple[int, ...] = (1, 5, 15)
    # A payment still in SentToBiller this long after the biller timeout is
    # moved to Unknown by the scheduler (the process may have died mid-flow).
    stale_sent_margin_seconds: int = 30

    # The in-process scheduler (app/scheduler.py): how often it runs the stale
    # sweep and the due re-queries, and when (Cairo time) it starts the
    # nightly reconciliation of the day before.
    scheduler_interval_seconds: int = 30
    nightly_reconciliation_time: time = time(2, 0)

    # Failed SMS / email / push: total attempts, then Undelivered.
    # The ERD caps notifications.attempts at 3.
    notification_max_attempts: int = 3


RULES = BusinessRules()
