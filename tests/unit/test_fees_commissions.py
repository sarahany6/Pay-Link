"""Fees (FR-16, US-16) and agent commission (FR-17, US-17)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest

from app.config import RULES
from app.modules.fees_commissions.commission_calculator import calculate_commission
from app.modules.fees_commissions.strategies import calculate_fee, is_promotion_active

TODAY = date(2026, 12, 15)


@dataclass
class Rule:
    fee_type: str
    fixed_amount: Decimal | None = None
    percentage: Decimal | None = None
    minimum_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    low_tier_fee: Decimal | None = None
    high_tier_fee: Decimal | None = None
    promotion_start: date | None = None
    promotion_end: date | None = None


def fixed_rule(**kw):
    return Rule("Fixed", fixed_amount=RULES.electricity_water_fee, **kw)


def mobile_rule(**kw):
    return Rule(
        "Percentage",
        percentage=RULES.mobile_fee_percentage,
        minimum_fee=RULES.mobile_fee_minimum,
        **kw,
    )


def internet_rule(**kw):
    return Rule(
        "Tiered",
        tier_threshold=RULES.internet_fee_threshold,
        low_tier_fee=RULES.internet_fee_low,
        high_tier_fee=RULES.internet_fee_high,
        **kw,
    )


@pytest.mark.parametrize("amount", ["5.00", "350.00", "500.00", "10000.00"])
def test_fixed_fee_is_2_50_for_any_amount(amount):
    assert calculate_fee(fixed_rule(), Decimal(amount), TODAY) == Decimal("2.50")


@pytest.mark.parametrize(
    ("amount", "fee"),
    [
        ("200.00", "3.00"),  # US-16: 1.5% of 200
        ("100.00", "1.50"),
        ("10000.00", "150.00"),
        ("101.00", "1.52"),  # 1.515 rounds half-up
        ("133.34", "2.00"),
        ("5.00", "1.00"),  # 0.075 -> minimum 1.00
        ("33.00", "1.00"),  # 0.495 -> minimum
        ("66.66", "1.00"),  # 0.9999 -> just below the minimum
        ("66.67", "1.00"),  # 1.00005 -> rounds to 1.00
        ("66.68", "1.00"),  # 1.0002 -> rounds to 1.00
        ("100.01", "1.50"),
    ],
)
def test_mobile_fee_is_1_5_percent_with_minimum_1(amount, fee):
    assert calculate_fee(mobile_rule(), Decimal(amount), TODAY) == Decimal(fee)


@pytest.mark.parametrize(
    ("amount", "fee"),
    [
        ("5.00", "2.00"),
        ("150.00", "2.00"),  # US-16
        ("199.99", "2.00"),
        ("200.00", "2.00"),  # US-16: 200 is still the low tier
        ("200.01", "4.00"),  # just above the threshold
        ("300.00", "4.00"),  # US-16
        ("10000.00", "4.00"),
    ],
)
def test_internet_fee_is_tiered_at_200(amount, fee):
    assert calculate_fee(internet_rule(), Decimal(amount), TODAY) == Decimal(fee)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 12, 9), "2.50"),  # day before the promotion
        (date(2026, 12, 10), "0.00"),  # first day is included
        (date(2026, 12, 15), "0.00"),
        (date(2026, 12, 20), "0.00"),  # last day is included
        (date(2026, 12, 21), "2.50"),  # day after
    ],
)
def test_promotion_fee_is_zero_only_between_the_dates(today, expected):
    rule = fixed_rule(
        promotion_start=date(2026, 12, 10), promotion_end=date(2026, 12, 20)
    )
    assert calculate_fee(rule, Decimal("350.00"), today) == Decimal(expected)


def test_promotion_overrides_every_fee_type():
    dates = {"promotion_start": date(2026, 12, 1), "promotion_end": date(2026, 12, 31)}
    for rule in (fixed_rule(**dates), mobile_rule(**dates), internet_rule(**dates)):
        assert calculate_fee(rule, Decimal("300.00"), TODAY) == Decimal("0.00")


def test_no_promotion_dates_means_no_promotion():
    assert not is_promotion_active(fixed_rule(), TODAY)


def test_fixed_fee_comes_from_the_rule_not_from_the_code():
    rule = Rule("Fixed", fixed_amount=Decimal("3.00"))
    assert calculate_fee(rule, Decimal("350.00"), TODAY) == Decimal("3.00")


def test_tier_threshold_comes_from_the_rule_not_from_the_code():
    rule = Rule(
        "Tiered",
        tier_threshold=Decimal("100.00"),
        low_tier_fee=Decimal("2.00"),
        high_tier_fee=Decimal("4.00"),
    )
    assert calculate_fee(rule, Decimal("150.00"), TODAY) == Decimal("4.00")


def test_fee_is_exact_decimal_with_two_places():
    fee = calculate_fee(mobile_rule(), Decimal("200.00"), TODAY)
    assert isinstance(fee, Decimal)
    assert fee.as_tuple().exponent == -2


def test_fee_rejects_float_and_non_positive_amounts():
    with pytest.raises(TypeError):
        calculate_fee(fixed_rule(), 350.0, TODAY)  # type: ignore[arg-type]
    for bad in ("0.00", "-1.00"):
        with pytest.raises(ValueError, match="greater than zero"):
            calculate_fee(fixed_rule(), Decimal(bad), TODAY)


def test_incomplete_or_unknown_rule_is_rejected():
    with pytest.raises(ValueError, match="incomplete"):
        calculate_fee(Rule("Fixed"), Decimal("10.00"), TODAY)
    with pytest.raises(ValueError, match="incomplete"):
        calculate_fee(Rule("Mystery"), Decimal("10.00"), TODAY)


@pytest.mark.parametrize(
    ("fee", "commission"),
    [
        ("2.50", "1.00"),  # US-17
        ("4.00", "1.60"),
        ("3.00", "1.20"),
        ("2.00", "0.80"),
        ("1.00", "0.40"),
        ("150.00", "60.00"),
        ("0.00", "0.00"),  # no fee, no commission
        ("0.01", "0.00"),  # rounds to zero: caller writes no ledger rows
    ],
)
def test_commission_is_40_percent_of_the_fee(fee, commission):
    result = calculate_commission(Decimal(fee))
    assert result == Decimal(commission)
    assert result.as_tuple().exponent == -2


def test_commission_rate_is_configurable_and_rejects_bad_input():
    assert calculate_commission(Decimal("2.50"), Decimal("50.00")) == Decimal("1.25")
    with pytest.raises(TypeError):
        calculate_commission(2.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="negative"):
        calculate_commission(Decimal("-1.00"))
