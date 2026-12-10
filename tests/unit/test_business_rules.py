"""Every number from the brief (sections 2.5 and 2.6), exactly, as Decimal."""

from dataclasses import fields
from decimal import Decimal

import pytest

from app.config import RULES, BusinessRules
from app.shared.money import to_money


def test_assignment_values_are_exact():
    assert RULES.basic_daily_limit == Decimal("5000.00")
    assert RULES.verified_daily_limit == Decimal("30000.00")
    assert RULES.min_single_payment == Decimal("5.00")
    assert RULES.max_single_payment == Decimal("10000.00")
    assert RULES.electricity_water_fee == Decimal("2.50")
    assert RULES.mobile_fee_percentage == Decimal("1.50")
    assert RULES.mobile_fee_minimum == Decimal("1.00")
    assert RULES.internet_fee_threshold == Decimal("200.00")
    assert RULES.internet_fee_low == Decimal("2.00")
    assert RULES.internet_fee_high == Decimal("4.00")
    assert RULES.promotion_fee == Decimal("0.00")
    assert RULES.agent_commission_rate == Decimal("40.00")
    assert RULES.velocity_max_payments == 5
    assert RULES.velocity_window_seconds == 60
    assert RULES.velocity_block_minutes == 10
    assert RULES.biller_timeout_seconds == 10
    assert RULES.requery_delays_minutes == (1, 5, 15)
    assert RULES.notification_max_attempts == 3


def test_no_money_value_is_a_float():
    for field in fields(BusinessRules):
        assert not isinstance(getattr(RULES, field.name), float), field.name


def test_money_values_are_decimal():
    money_names = [
        "basic_daily_limit",
        "verified_daily_limit",
        "min_single_payment",
        "max_single_payment",
        "electricity_water_fee",
        "mobile_fee_percentage",
        "mobile_fee_minimum",
        "internet_fee_threshold",
        "internet_fee_low",
        "internet_fee_high",
        "promotion_fee",
        "agent_commission_rate",
    ]
    for name in money_names:
        assert isinstance(getattr(RULES, name), Decimal), name


def test_rules_are_read_only():
    with pytest.raises(AttributeError):
        RULES.basic_daily_limit = Decimal("1.00")  # type: ignore[misc]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("0.995"), Decimal("1.00")),  # half-up
        (Decimal("0.994"), Decimal("0.99")),
        (Decimal("1.515"), Decimal("1.52")),
        (Decimal("1.525"), Decimal("1.53")),
        (2, Decimal("2.00")),
        ("2.5", Decimal("2.50")),
    ],
)
def test_to_money_rounds_half_up_to_two_places(value, expected):
    assert to_money(value) == expected
    assert to_money(value).as_tuple().exponent == -2


def test_to_money_rejects_float():
    with pytest.raises(TypeError):
        to_money(2.5)  # type: ignore[arg-type]
