"""update_fee_rule: an admin edits a fee rule without a redeploy (US-24).

The rule is replaced as a whole (type, values and promotion dates), and it is
checked the same way the fee strategies read it: strategy_for must find a
strategy for it, and the fee_rules checks must hold. Decisions these tests
encode (agreed before writing them):
  - only the values the type uses are kept; the other value columns become
    NULL (a Fixed rule has no percentage left over from an old type);
  - giving a value the type does not use is refused, not ignored;
  - money and percentages must be Decimal, not negative, at most 2 places;
    a percentage is at most 100;
  - promotion dates are given together (or both left out), end >= start;
  - the name is not edited; the function only flushes (the route commits);
  - a refused edit changes nothing.
The test that matters most for the brief: the next quote_fee uses the new
value, in the same process, with no restart.
"""

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from app.modules.fees_commissions import (
    FeeRuleNotFound,
    FeeRuleView,
    FeesCommissionsError,
    InvalidFeeRule,
    quote_fee,
    update_fee_rule,
)

TODAY = date(2026, 12, 15)
UNKNOWN_RULE_ID = 987654321


def fee_for(session, rule_id, amount="350.00", today=TODAY):
    return quote_fee(
        session, fee_rule_id=rule_id, bill_amount=Decimal(amount), today=today
    ).fee


def test_invalid_fee_rule_is_a_module_error_and_a_value_error():
    assert issubclass(InvalidFeeRule, FeesCommissionsError)
    assert issubclass(InvalidFeeRule, ValueError)


# ---- the edit is used at once -------------------------------------------------------------
def test_the_next_quote_uses_the_new_fixed_fee_without_a_restart(session, fixed_rule):
    assert fee_for(session, fixed_rule.id) == Decimal("2.50")

    update_fee_rule(session, fixed_rule.id, fee_type="Fixed", fixed_amount=Decimal("3.00"))

    assert fee_for(session, fixed_rule.id) == Decimal("3.00")


def test_a_fixed_rule_can_become_a_percentage_rule(session, fixed_rule):
    updated = update_fee_rule(
        session,
        fixed_rule.id,
        fee_type="Percentage",
        percentage=Decimal("2.00"),
        minimum_fee=Decimal("1.50"),
    )

    assert updated == FeeRuleView(
        id=fixed_rule.id,
        name="Fixed 2.50",
        fee_type="Percentage",
        fixed_amount=None,
        percentage=Decimal("2.00"),
        minimum_fee=Decimal("1.50"),
        tier_threshold=None,
        low_tier_fee=None,
        high_tier_fee=None,
        promotion_start=None,
        promotion_end=None,
    )
    assert fee_for(session, fixed_rule.id, "350.00") == Decimal("7.00")
    assert fee_for(session, fixed_rule.id, "10.00") == Decimal("1.50")  # the minimum


def test_a_percentage_rule_can_become_a_tiered_rule(session, mobile_rule):
    updated = update_fee_rule(
        session,
        mobile_rule.id,
        fee_type="Tiered",
        tier_threshold=Decimal("100.00"),
        low_tier_fee=Decimal("1.00"),
        high_tier_fee=Decimal("3.00"),
    )

    assert (updated.percentage, updated.minimum_fee) == (None, None)
    assert fee_for(session, mobile_rule.id, "100.00") == Decimal("1.00")
    assert fee_for(session, mobile_rule.id, "100.01") == Decimal("3.00")


def test_a_percentage_rule_without_a_minimum_is_allowed(session, fixed_rule):
    updated = update_fee_rule(
        session, fixed_rule.id, fee_type="Percentage", percentage=Decimal("1.00")
    )

    assert updated.minimum_fee is None
    assert fee_for(session, fixed_rule.id, "350.00") == Decimal("3.50")


def test_old_values_are_cleared_in_the_database_too(session, internet_rule):
    update_fee_rule(session, internet_rule.id, fee_type="Fixed", fixed_amount=Decimal("2.00"))
    session.expire_all()

    assert internet_rule.fee_type == "Fixed"
    assert internet_rule.tier_threshold is None
    assert internet_rule.low_tier_fee is None
    assert internet_rule.high_tier_fee is None


def test_the_result_is_a_frozen_copy(session, fixed_rule):
    updated = update_fee_rule(
        session, fixed_rule.id, fee_type="Fixed", fixed_amount=Decimal("3.00")
    )

    with pytest.raises(dataclasses.FrozenInstanceError):
        updated.fixed_amount = Decimal("0.00")


# ---- promotion dates ----------------------------------------------------------------------
def test_a_promotion_makes_the_fee_zero_inside_its_dates(session, fixed_rule):
    update_fee_rule(
        session,
        fixed_rule.id,
        fee_type="Fixed",
        fixed_amount=Decimal("2.50"),
        promotion_start=date(2026, 12, 15),
        promotion_end=date(2026, 12, 15),  # one day is allowed
    )

    quote = quote_fee(
        session, fee_rule_id=fixed_rule.id, bill_amount=Decimal("350.00"), today=TODAY
    )
    assert (quote.fee, quote.promotion_applied) == (Decimal("0.00"), True)
    assert fee_for(session, fixed_rule.id, today=date(2026, 12, 16)) == Decimal("2.50")


def test_leaving_the_dates_out_ends_a_promotion(session, promoted_rule):
    updated = update_fee_rule(
        session, promoted_rule.id, fee_type="Fixed", fixed_amount=Decimal("2.50")
    )

    assert (updated.promotion_start, updated.promotion_end) == (None, None)
    assert fee_for(session, promoted_rule.id) == Decimal("2.50")


@pytest.mark.parametrize(
    "dates",
    [
        {"promotion_start": date(2026, 12, 10)},
        {"promotion_end": date(2026, 12, 20)},
        {"promotion_start": date(2026, 12, 20), "promotion_end": date(2026, 12, 19)},
        {"promotion_start": "2026-12-10", "promotion_end": "2026-12-20"},
    ],
    ids=["start only", "end only", "end before start", "text dates"],
)
def test_bad_promotion_dates_are_refused(session, fixed_rule, dates):
    with pytest.raises(InvalidFeeRule, match="promotion"):
        update_fee_rule(
            session, fixed_rule.id, fee_type="Fixed", fixed_amount=Decimal("2.50"), **dates
        )


# ---- refused edits ------------------------------------------------------------------------
@pytest.mark.parametrize(
    "edit",
    [
        {"fee_type": "Fixed"},
        {"fee_type": "Percentage", "minimum_fee": Decimal("1.00")},
        {
            "fee_type": "Tiered",
            "tier_threshold": Decimal("200.00"),
            "low_tier_fee": Decimal("2.00"),
        },
        {"fee_type": "Free"},
        {"fee_type": "fixed", "fixed_amount": Decimal("2.00")},
        {"fee_type": None},
    ],
    ids=[
        "fixed without amount",
        "percentage without percentage",
        "tiered without high fee",
        "unknown type",
        "lower-case type",
        "no type",
    ],
)
def test_an_incomplete_rule_or_unknown_type_is_refused(session, fixed_rule, edit):
    with pytest.raises(InvalidFeeRule):
        update_fee_rule(session, fixed_rule.id, **edit)

    assert fee_for(session, fixed_rule.id) == Decimal("2.50")


@pytest.mark.parametrize(
    "edit",
    [
        {"fee_type": "Fixed", "fixed_amount": Decimal("2.00"), "percentage": Decimal("1.00")},
        {"fee_type": "Fixed", "fixed_amount": Decimal("2.00"), "minimum_fee": Decimal("1.00")},
        {
            "fee_type": "Percentage",
            "percentage": Decimal("1.00"),
            "high_tier_fee": Decimal("4.00"),
        },
    ],
    ids=["fixed with percentage", "fixed with minimum", "percentage with tier fee"],
)
def test_a_value_the_type_does_not_use_is_refused(session, fixed_rule, edit):
    with pytest.raises(InvalidFeeRule, match="not used"):
        update_fee_rule(session, fixed_rule.id, **edit)


@pytest.mark.parametrize(
    "edit",
    [
        {"fee_type": "Fixed", "fixed_amount": 2.5},
        {"fee_type": "Fixed", "fixed_amount": 2},
        {"fee_type": "Fixed", "fixed_amount": "2.50"},
        {"fee_type": "Fixed", "fixed_amount": Decimal("-0.01")},
        {"fee_type": "Fixed", "fixed_amount": Decimal("2.505")},
        {"fee_type": "Fixed", "fixed_amount": Decimal("10000000000.00")},
        {"fee_type": "Fixed", "fixed_amount": Decimal("NaN")},
        {"fee_type": "Percentage", "percentage": Decimal("100.01")},
        {"fee_type": "Percentage", "percentage": Decimal("1.5"), "minimum_fee": 1.0},
    ],
    ids=[
        "float",
        "int",
        "text",
        "negative",
        "3 places",
        "above NUMERIC(12,2)",
        "NaN",
        "percentage above 100",
        "float minimum",
    ],
)
def test_bad_values_are_refused(session, fixed_rule, edit):
    with pytest.raises(InvalidFeeRule):
        update_fee_rule(session, fixed_rule.id, **edit)

    assert fee_for(session, fixed_rule.id) == Decimal("2.50")


def test_a_zero_fee_and_100_percent_are_allowed(session, fixed_rule, mobile_rule):
    update_fee_rule(session, fixed_rule.id, fee_type="Fixed", fixed_amount=Decimal("0.00"))
    update_fee_rule(session, mobile_rule.id, fee_type="Percentage", percentage=Decimal("100"))

    assert fee_for(session, fixed_rule.id) == Decimal("0.00")
    assert fee_for(session, mobile_rule.id, "10.00") == Decimal("10.00")


def test_an_unknown_rule_raises_fee_rule_not_found(session):
    with pytest.raises(FeeRuleNotFound):
        update_fee_rule(
            session, UNKNOWN_RULE_ID, fee_type="Fixed", fixed_amount=Decimal("2.50")
        )
