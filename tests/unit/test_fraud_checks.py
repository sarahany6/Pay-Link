"""Payment limits (FR-18, US-18), velocity (FR-19, US-19), blocked accounts
(FR-21, US-21) and fee/limit edits (US-24), through the fraud-check chain."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from app.config import RULES
from app.modules.fraud_checks.rules import (
    FraudConfigurationError,
    PaymentContext,
    build_chain,
    run_fraud_checks,
)

NOW = datetime(2026, 12, 15, 12, 0, 0)


@dataclass
class Row:
    rule_type: str
    id: int
    is_active: bool = True
    max_payments: int | None = None
    window_seconds: int | None = None
    block_minutes: int | None = None
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None



def all_rules():
    return [
        Row("DailyLimit", id=1),
        Row(
            "VelocityLimit",
            id=2,
            max_payments=5,
            window_seconds=60,
            block_minutes=10,
        ),
        Row("BlockedAccount", id=3),
        Row(
            "SingleAmountLimit",
            id=4,
            min_amount=RULES.min_single_payment,
            max_amount=RULES.max_single_payment,
        ),
    ]


def ctx(**kw):
    base = {
        "amount": Decimal("200.00"),
        "daily_limit": RULES.basic_daily_limit,
        "paid_today": Decimal("0.00"),
        "recent_payment_times": [],
        "now": NOW,
    }
    base.update(kw)
    return PaymentContext(**base)


def check(**kw):
    return run_fraud_checks(all_rules(), ctx(**kw))


def seconds_ago(*seconds):
    return [NOW - timedelta(seconds=s) for s in seconds]


# ---- single payment limits: 5 EGP minimum, 10,000 EGP maximum --------------
@pytest.mark.parametrize("amount", ["5.00", "5.01", "200.00", "9999.99", "10000.00"])
def test_single_amount_inside_the_limits_is_allowed(amount):
    # verified daily limit, so the 10,000 boundary is not stopped by the daily rule
    decision = check(amount=Decimal(amount), daily_limit=RULES.verified_daily_limit)
    assert not decision.rejected


def test_a_10000_payment_is_still_stopped_by_the_basic_daily_limit():
    decision = check(amount=Decimal("10000.00"))
    assert decision.reason == "daily limit exceeded"


@pytest.mark.parametrize("amount", ["4.00", "4.99", "0.01"])
def test_single_amount_below_5_is_rejected(amount):
    decision = check(amount=Decimal(amount))
    assert decision.rejected
    assert decision.reason == "amount is below the 5 EGP minimum"
    assert decision.rule_type == "SingleAmountLimit"


@pytest.mark.parametrize("amount", ["10000.01", "10500.00"])
def test_single_amount_above_10000_is_rejected(amount):
    decision = check(amount=Decimal(amount))
    assert decision.rejected
    assert decision.reason == "amount is above the 10,000 EGP maximum"


# ---- daily limit: 5,000 basic, 30,000 verified ------------------------------
def test_basic_customer_over_the_daily_limit_is_rejected():  # US-18
    decision = check(paid_today=Decimal("4900.00"), amount=Decimal("200.00"))
    assert decision.rejected
    assert decision.reason == "daily limit exceeded"
    assert decision.rule_type == "DailyLimit"


def test_basic_customer_reaching_exactly_5000_is_allowed():
    assert not check(paid_today=Decimal("4900.00"), amount=Decimal("100.00")).rejected


def test_basic_customer_one_cent_over_5000_is_rejected():
    decision = check(paid_today=Decimal("4900.00"), amount=Decimal("100.01"))
    assert decision.reason == "daily limit exceeded"


def test_verified_customer_over_the_daily_limit_is_rejected():  # US-18
    decision = check(
        daily_limit=RULES.verified_daily_limit,
        paid_today=Decimal("29900.00"),
        amount=Decimal("200.00"),
    )
    assert decision.rejected
    assert decision.reason == "daily limit exceeded"


def test_verified_customer_reaching_exactly_30000_is_allowed():
    decision = check(
        daily_limit=RULES.verified_daily_limit,
        paid_today=Decimal("29900.00"),
        amount=Decimal("100.00"),
    )
    assert not decision.rejected


def test_a_raised_daily_limit_applies_to_the_next_payment():  # US-24
    over_basic = {"paid_today": Decimal("4900.00"), "amount": Decimal("200.00")}
    assert check(**over_basic).rejected
    assert not check(daily_limit=Decimal("6000.00"), **over_basic).rejected


# ---- velocity: more than 5 payments in 60 seconds -> blocked 10 minutes -----
def test_sixth_payment_in_60_seconds_is_rejected_and_blocks_for_10_minutes():
    decision = check(recent_payment_times=seconds_ago(1, 2, 3, 4, 5))  # US-19
    assert decision.rejected
    assert decision.rule_type == "VelocityLimit"
    assert decision.block_until == NOW + timedelta(minutes=10)
    assert decision.reason == "too many payments: account blocked for 10 minutes"


def test_fifth_payment_in_60_seconds_is_allowed():
    decision = check(recent_payment_times=seconds_ago(1, 2, 3, 4))
    assert not decision.rejected
    assert decision.block_until is None


def test_payment_exactly_60_seconds_old_is_outside_the_window():
    assert not check(recent_payment_times=seconds_ago(1, 2, 3, 4, 60)).rejected


def test_payment_59_seconds_old_is_inside_the_window():
    assert check(recent_payment_times=seconds_ago(1, 2, 3, 4, 59)).rejected


def test_old_payments_do_not_count():
    assert not check(
        recent_payment_times=seconds_ago(120, 130, 140, 150, 160, 170)
    ).rejected


# ---- blocked accounts ---------------------------------------------------------
def test_blocked_account_is_rejected():  # US-21
    decision = check(account_status="Blocked")
    assert decision.rejected
    assert decision.reason == "account is blocked"
    assert decision.rule_type == "BlockedAccount"


def test_account_blocked_until_a_future_time_is_rejected():
    future = NOW + timedelta(minutes=3)
    assert check(account_status="Blocked", blocked_until=future).rejected


def test_block_that_has_expired_no_longer_rejects():
    past = NOW - timedelta(seconds=1)
    assert not check(account_status="Blocked", blocked_until=past).rejected
    assert check(
        account_status="Blocked", blocked_until=NOW + timedelta(seconds=1)
    ).rejected


def test_active_account_is_allowed():
    assert not check(account_status="Active").rejected


# ---- the chain itself -----------------------------------------------------------
def test_chain_stops_at_the_first_rejection():
    decision = check(account_status="Blocked", amount=Decimal("4.00"))
    assert decision.rule_type == "BlockedAccount"


def test_all_required_active_rules_use_the_existing_chain_order():
    current = build_chain(all_rules())
    chain_order = []
    while current is not None:
        chain_order.append(current.rule_type)
        current = current._next

    assert chain_order == [
        "BlockedAccount",
        "SingleAmountLimit",
        "DailyLimit",
        "VelocityLimit",
    ]


def test_inactive_rules_are_skipped():
    rules = [
        replace_active(r) if r.rule_type == "SingleAmountLimit" else r
        for r in all_rules()
    ]
    assert not run_fraud_checks(rules, ctx(amount=Decimal("4.00"))).rejected


def test_all_required_rules_inactive_allows_everything():
    rules = [replace_active(rule) for rule in all_rules()]

    assert build_chain(rules) is None
    assert not run_fraud_checks(rules, ctx(amount=Decimal("4.00"))).rejected


@pytest.mark.parametrize(
    "missing_type",
    ["BlockedAccount", "SingleAmountLimit", "DailyLimit", "VelocityLimit"],
)
def test_missing_required_rule_raises_configuration_error(missing_type):
    rules = [rule for rule in all_rules() if rule.rule_type != missing_type]

    with pytest.raises(FraudConfigurationError, match=missing_type):
        build_chain(rules)


def test_duplicate_active_daily_limit_rules_raise_configuration_error():
    rules = [*all_rules(), Row("DailyLimit", id=5)]

    with pytest.raises(
        FraudConfigurationError, match="duplicate fraud rule types: DailyLimit"
    ):
        build_chain(rules)


def test_duplicate_daily_limit_rules_raise_when_one_is_inactive():
    rules = [*all_rules(), Row("DailyLimit", id=5, is_active=False)]

    with pytest.raises(
        FraudConfigurationError, match="duplicate fraud rule types: DailyLimit"
    ):
        build_chain(rules)


def test_multiple_velocity_limit_rules_are_supported():
    rules = [rule for rule in all_rules() if rule.rule_type != "VelocityLimit"]
    rules.extend(
        Row(
            "VelocityLimit",
            id=rule_id,
            max_payments=5,
            window_seconds=window_seconds,
            block_minutes=10,
        )
        for rule_id, window_seconds in ((5, 30), (6, 120), (7, 60))
    )

    current = build_chain(rules)
    chain_order = []
    while current is not None:
        chain_order.append(current.rule_type)
        current = current._next

    assert chain_order == [
        "BlockedAccount",
        "SingleAmountLimit",
        "DailyLimit",
        "VelocityLimit",
        "VelocityLimit",
        "VelocityLimit",
    ]


def test_incomplete_rule_row_is_rejected():
    rules = all_rules()
    incomplete_velocity = Row("VelocityLimit", id=5)
    rules = [
        incomplete_velocity if rule.rule_type == "VelocityLimit" else rule
        for rule in rules
    ]
    with pytest.raises(ValueError, match="needs"):
        build_chain(rules)

    rules = all_rules()
    incomplete_single = Row("SingleAmountLimit", id=6)
    rules = [
        incomplete_single if rule.rule_type == "SingleAmountLimit" else rule
        for rule in rules
    ]
    with pytest.raises(ValueError, match="needs"):
        build_chain(rules)
    with pytest.raises(ValueError, match="unknown"):
        build_chain([*all_rules(), Row("Mystery", id=7)])


def replace_active(row):
    return replace(row, is_active=False)
