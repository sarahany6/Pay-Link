"""The seed data holds the assignment values and respects the ERD CHECK rules."""

from decimal import Decimal

from app.config import seed_data

LEVELS = {row["name"]: row["daily_limit"] for row in seed_data.VERIFICATION_LEVELS}
FEE_RULES = {row["name"]: row for row in seed_data.FEE_RULES}


def all_values():
    for group in (
        seed_data.VERIFICATION_LEVELS,
        seed_data.FEE_RULES,
        seed_data.BILLER_SERVICES,
        seed_data.FRAUD_RULES,
    ):
        for row in group:
            yield from row.values()


def test_daily_limits():
    assert LEVELS == {"Basic": Decimal("5000.00"), "Verified": Decimal("30000.00")}
    assert all(limit > 0 for limit in LEVELS.values())  # CHECK daily_limit > 0


def test_fee_rules_match_the_brief():
    assert FEE_RULES["Electricity fixed fee"]["fixed_amount"] == Decimal("2.50")
    assert FEE_RULES["Water fixed fee"]["fixed_amount"] == Decimal("2.50")
    mobile = FEE_RULES["Mobile top-up fee"]
    assert (mobile["percentage"], mobile["minimum_fee"]) == (
        Decimal("1.50"),
        Decimal("1.00"),
    )
    internet = FEE_RULES["Internet tiered fee"]
    assert internet["tier_threshold"] == Decimal("200.00")
    assert internet["low_tier_fee"] == Decimal("2.00")
    assert internet["high_tier_fee"] == Decimal("4.00")


def test_fee_rules_have_the_columns_their_type_needs():  # fee_rules CHECKs
    needs = {
        "Fixed": ["fixed_amount"],
        "Percentage": ["percentage"],
        "Tiered": ["tier_threshold", "low_tier_fee", "high_tier_fee"],
    }
    for row in seed_data.FEE_RULES:
        assert row["fee_type"] in needs
        for column in needs[row["fee_type"]]:
            assert row[column] is not None
            assert row[column] >= 0
        assert "promotion_start" not in row  # no promotion by default


def test_every_service_points_to_a_seeded_biller_and_fee_rule():
    billers = {row["name"] for row in seed_data.BILLERS}
    for service in seed_data.BILLER_SERVICES:
        assert service["biller"] in billers
        assert service["fee_rule"] in FEE_RULES
        assert service["min_amount"] == Decimal("5.00")
        assert service["max_amount"] == Decimal("10000.00")
        assert service["max_amount"] >= service["min_amount"]
        assert isinstance(service["required_fields"], list)  # CHECK jsonb array


def test_required_fields_from_the_user_stories():
    fields = {s["name"]: s["required_fields"] for s in seed_data.BILLER_SERVICES}
    assert fields["Electricity bill"] == ["meter_number"]  # US-7
    assert fields["Mobile top-up"] == ["phone_number"]


def test_the_three_mock_billers_have_unique_keys():
    keys = [row["integration_key"] for row in seed_data.BILLERS]
    names = [row["name"] for row in seed_data.BILLERS]
    assert names == ["ElectroCo", "AquaCo", "TopUpNet"]
    assert len(set(keys)) == len(keys)


def test_fraud_rules_match_the_brief():
    rules = {row["rule_type"]: row for row in seed_data.FRAUD_RULES}
    assert set(rules) == {
        "BlockedAccount",
        "SingleAmountLimit",
        "DailyLimit",
        "VelocityLimit",
    }
    single = rules["SingleAmountLimit"]
    assert (single["min_amount"], single["max_amount"]) == (
        Decimal("5.00"),
        Decimal("10000.00"),
    )
    velocity = rules["VelocityLimit"]
    assert velocity["max_payments"] == 5
    assert velocity["window_seconds"] == 60
    assert velocity["block_minutes"] == 10


def test_seed_data_has_no_floats():
    assert not any(isinstance(value, float) for value in all_values())
    
