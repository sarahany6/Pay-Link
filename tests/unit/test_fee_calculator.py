from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.modules.fees_commissions.fee_calculator import FeeCalculator

PROMO_START = date(2026, 12, 1)
PROMO_END = date(2026, 12, 10)
MIDDLE_DAY = date(2026, 12, 5)


def make_config():
    # A fresh dict each time, so one test cannot change another test.
    return {
        "fees": {
            "electricity": {"type": "fixed", "amount": "2.50"},
            "water": {"type": "fixed", "amount": "2.50"},
            "mobile": {"type": "percentage", "rate": "1.5", "minimum": "1.00"},
            "internet": {
                "type": "tiered",
                "threshold": "200",
                "low_fee": "2.00",
                "high_fee": "4.00",
            },
        },
        "promotion": {"biller": "topupnet", "start": PROMO_START, "end": PROMO_END},
    }


def fee_for(service, amount, biller="electroco", today=MIDDLE_DAY, config=None):
    calculator = FeeCalculator(config or make_config())
    return calculator.calculate(service, Decimal(amount), biller, today)


def assert_fee(actual, expected):
    # Checks the value AND that it has exactly 2 decimals.
    assert actual == Decimal(expected)
    assert actual.as_tuple().exponent == -2


# --- Fixed fee (US-16) ---

def test_fixed_water():
    assert_fee(fee_for("water", "500.00", "aquaco"), "2.50")


def test_fixed_electricity():
    assert_fee(fee_for("electricity", "350.00", "electroco"), "2.50")


@pytest.mark.parametrize("amount", ["5.00", "10000.00"])
def test_fixed_ignores_amount(amount):
    assert_fee(fee_for("water", amount, "aquaco"), "2.50")


# --- Percentage fee (US-16) ---

def test_mobile_200():
    assert_fee(fee_for("mobile", "200.00"), "3.00")


def test_mobile_above_minimum():
    assert_fee(fee_for("mobile", "100.00"), "1.50")


def test_mobile_minimum():
    # 1.5% of 10.00 is 0.15, so the 1.00 minimum applies.
    assert_fee(fee_for("mobile", "10.00"), "1.00")


def test_mobile_rounding_half_up():
    # 1.5% of 333.33 is 4.99995, which rounds up to 5.00.
    assert_fee(fee_for("mobile", "333.33"), "5.00")


# --- Tiered fee (US-16) ---

def test_internet_150():
    assert_fee(fee_for("internet", "150.00", "netco"), "2.00")


def test_internet_200_is_still_low_tier():
    assert_fee(fee_for("internet", "200.00", "netco"), "2.00")


def test_internet_just_above_200_is_high_tier():
    assert_fee(fee_for("internet", "200.01", "netco"), "4.00")


def test_internet_300():
    assert_fee(fee_for("internet", "300.00", "netco"), "4.00")


# --- Promotion: topupnet mobile 200 normally costs 3.00 ---

def test_promo_first_day():
    assert_fee(fee_for("mobile", "200.00", "topupnet", today=PROMO_START), "0.00")


def test_promo_last_day():
    assert_fee(fee_for("mobile", "200.00", "topupnet", today=PROMO_END), "0.00")


def test_promo_day_before_gives_normal_fee():
    day = PROMO_START - timedelta(days=1)
    assert_fee(fee_for("mobile", "200.00", "topupnet", today=day), "3.00")


def test_promo_day_after_gives_normal_fee():
    day = PROMO_END + timedelta(days=1)
    assert_fee(fee_for("mobile", "200.00", "topupnet", today=day), "3.00")


def test_promo_other_biller_gives_normal_fee():
    assert_fee(fee_for("water", "500.00", "aquaco", today=MIDDLE_DAY), "2.50")


def test_promo_not_configured_gives_normal_fee():
    config = make_config()
    config["promotion"] = None
    assert_fee(fee_for("mobile", "200.00", "topupnet", config=config), "3.00")


# --- Values come from config, not from code ---

def test_fixed_fee_comes_from_config():
    config = make_config()
    config["fees"]["water"]["amount"] = "3.00"
    assert_fee(fee_for("water", "500.00", "aquaco", config=config), "3.00")


def test_tier_limit_comes_from_config():
    config = make_config()
    config["fees"]["internet"]["threshold"] = "100"
    assert_fee(fee_for("internet", "150.00", "netco", config=config), "4.00")


# --- Bad input ---

def test_unknown_service_type_raises_clear_error():
    with pytest.raises(ValueError, match="Unknown service type"):
        fee_for("elecricity", "350.00", "electroco")


def test_unknown_fee_type_in_config_raises_clear_error():
    config = make_config()
    config["fees"]["water"]["type"] = "fixd"
    with pytest.raises(ValueError, match="Unknown fee type"):
        FeeCalculator(config)
