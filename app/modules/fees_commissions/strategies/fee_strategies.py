"""Fee strategies (Strategy pattern): fixed, percentage and tiered, plus the
promotion override. Pure logic: no database access.

A rule is any object with the fee_rules columns (a FeeRule model row works).
"""

from datetime import date
from decimal import Decimal
from typing import Protocol

from app.config import RULES
from app.shared.money import to_money


class FeeRuleLike(Protocol):
    fee_type: str
    fixed_amount: Decimal | None
    percentage: Decimal | None
    minimum_fee: Decimal | None
    tier_threshold: Decimal | None
    low_tier_fee: Decimal | None
    high_tier_fee: Decimal | None
    promotion_start: date | None
    promotion_end: date | None


class FeeStrategy(Protocol):
    def calculate(self, amount: Decimal) -> Decimal: ...


class FixedFee:
    def __init__(self, fixed_amount: Decimal) -> None:
        self._fixed_amount = fixed_amount

    def calculate(self, amount: Decimal) -> Decimal:
        return to_money(self._fixed_amount)


class PercentageFee:
    """percentage is in percent (1.50 = 1.5%); the fee is never below minimum_fee."""

    def __init__(self, percentage: Decimal, minimum_fee: Decimal | None) -> None:
        self._percentage = percentage
        self._minimum_fee = minimum_fee or Decimal(0)

    def calculate(self, amount: Decimal) -> Decimal:
        fee = to_money(amount * self._percentage / Decimal(100))
        return max(fee, to_money(self._minimum_fee))


class TieredFee:
    """low_tier_fee up to and including the threshold, high_tier_fee above it."""

    def __init__(
        self, tier_threshold: Decimal, low_tier_fee: Decimal, high_tier_fee: Decimal
    ) -> None:
        self._threshold = tier_threshold
        self._low = low_tier_fee
        self._high = high_tier_fee

    def calculate(self, amount: Decimal) -> Decimal:
        return to_money(self._low if amount <= self._threshold else self._high)


def strategy_for(rule: FeeRuleLike) -> FeeStrategy:
    """Pick the strategy that matches rule.fee_type."""
    if rule.fee_type == "Fixed" and rule.fixed_amount is not None:
        return FixedFee(rule.fixed_amount)
    if rule.fee_type == "Percentage" and rule.percentage is not None:
        return PercentageFee(rule.percentage, rule.minimum_fee)
    if (
        rule.fee_type == "Tiered"
        and rule.tier_threshold is not None
        and rule.low_tier_fee is not None
        and rule.high_tier_fee is not None
    ):
        return TieredFee(rule.tier_threshold, rule.low_tier_fee, rule.high_tier_fee)
    raise ValueError(f"fee rule is incomplete or has an unknown type: {rule.fee_type}")


def is_promotion_active(rule: FeeRuleLike, today: date) -> bool:
    """True from promotion_start to promotion_end, both days included."""
    if rule.promotion_start is None or rule.promotion_end is None:
        return False
    return rule.promotion_start <= today <= rule.promotion_end


def calculate_fee(rule: FeeRuleLike, amount: Decimal, today: date) -> Decimal:
    """Service fee for a bill amount; 0.00 during the rule's promotion period."""
    if isinstance(amount, float):
        raise TypeError("amount must be Decimal, never float")
    if amount <= 0:
        raise ValueError("amount must be greater than zero")
    if is_promotion_active(rule, today):
        return to_money(RULES.promotion_fee)
    return strategy_for(rule).calculate(amount)
