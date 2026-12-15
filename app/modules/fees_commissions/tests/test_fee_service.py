"""quote_fee against real PostgreSQL (one connection, rolled back after each test).

The fee and commission numbers come from the existing pure functions
(calculate_fee, calculate_commission), which tests/unit/test_fees_commissions.py
already covers in detail. These tests check the service around them: it loads
the right rule from the database, passes it on, adds the commission only for an
agent payment, reports the promotion, and refuses unknown rules and floats.
"""

import dataclasses
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.modules.fees_commissions import FeeQuote, FeeRuleNotFound, quote_fee

TODAY = date(2026, 12, 15)
UNKNOWN_RULE_ID = 987654321


def quote(session, rule, amount="350.00", *, today=TODAY, has_agent=False):
    """Call quote_fee for a stored rule, with defaults for the other arguments."""
    return quote_fee(
        session,
        fee_rule_id=rule.id,
        bill_amount=Decimal(amount),
        today=today,
        has_agent=has_agent,
    )


def test_fixed_rule_with_agent_gives_fee_2_50_and_commission_1_00(session, fixed_rule):
    result = quote(session, fixed_rule, has_agent=True)

    assert result == FeeQuote(
        fee=Decimal("2.50"), commission=Decimal("1.00"), promotion_applied=False
    )


def test_without_agent_commission_is_0_00(session, fixed_rule):
    # Called directly, without has_agent, so quote_fee's own default is tested.
    result = quote_fee(
        session,
        fee_rule_id=fixed_rule.id,
        bill_amount=Decimal("350.00"),
        today=TODAY,
    )

    assert result.fee == Decimal("2.50")
    assert str(result.commission) == "0.00"
    assert result.promotion_applied is False


def test_fee_and_commission_are_decimals_with_two_places(session, fixed_rule):
    result = quote(session, fixed_rule, has_agent=True)

    for value in (result.fee, result.commission):
        assert isinstance(value, Decimal)
        assert value.as_tuple().exponent == -2


@pytest.mark.parametrize(
    ("amount", "fee", "commission"),
    [
        ("200.00", "3.00", "1.20"),  # 1.5% of 200
        ("5.00", "1.00", "0.40"),  # 1.5% is 0.075, so the 1.00 minimum applies
    ],
)
def test_mobile_percentage_rule_with_minimum(
    session, mobile_rule, amount, fee, commission
):
    result = quote(session, mobile_rule, amount, has_agent=True)

    assert result.fee == Decimal(fee)
    assert result.commission == Decimal(commission)


@pytest.mark.parametrize(
    ("amount", "fee", "commission"),
    [
        ("200.00", "2.00", "0.80"),  # 200 is still the low tier
        ("200.01", "4.00", "1.60"),  # just above the threshold
    ],
)
def test_tiered_rule_at_200_and_200_01(
    session, internet_rule, amount, fee, commission
):
    result = quote(session, internet_rule, amount, has_agent=True)

    assert result.fee == Decimal(fee)
    assert result.commission == Decimal(commission)


def test_active_promotion_gives_no_fee_and_no_commission(session, promoted_rule):
    result = quote(session, promoted_rule, has_agent=True)

    assert result == FeeQuote(
        fee=Decimal("0.00"), commission=Decimal("0.00"), promotion_applied=True
    )


@pytest.mark.parametrize(
    ("today", "fee", "commission", "promotion_applied"),
    [
        (date(2026, 12, 20), "0.00", "0.00", True),  # last day is included
        (date(2026, 12, 21), "2.50", "1.00", False),  # day after is excluded
    ],
)
def test_promotion_last_day_included_and_day_after_excluded(
    session, promoted_rule, today, fee, commission, promotion_applied
):
    result = quote(session, promoted_rule, today=today, has_agent=True)

    assert result == FeeQuote(
        fee=Decimal(fee),
        commission=Decimal(commission),
        promotion_applied=promotion_applied,
    )


def test_unknown_rule_id_raises_fee_rule_not_found(session):
    with pytest.raises(FeeRuleNotFound):
        quote_fee(
            session,
            fee_rule_id=UNKNOWN_RULE_ID,
            bill_amount=Decimal("350.00"),
            today=TODAY,
        )


def test_float_bill_amount_raises_type_error(session, fixed_rule):
    with pytest.raises(TypeError):
        quote_fee(
            session,
            fee_rule_id=fixed_rule.id,
            bill_amount=350.0,  # type: ignore[arg-type]
            today=TODAY,
        )


def test_rule_changed_in_database_changes_the_next_quote(session, fixed_rule):
    rule_id = fixed_rule.id
    first = quote(session, fixed_rule)

    # Plain SQL, like an admin changing the rule: the FeeRule object already
    # loaded in this session is NOT updated by this statement.
    session.execute(
        text("UPDATE fee_rules SET fixed_amount = 3.00 WHERE id = :id"),
        {"id": rule_id},
    )
    second = quote(session, fixed_rule)

    assert first.fee == Decimal("2.50")
    assert second.fee == Decimal("3.00")


def test_fee_quote_is_frozen(session, fixed_rule):
    result = quote(session, fixed_rule)

    with pytest.raises(dataclasses.FrozenInstanceError):
        result.fee = Decimal("0.00")
