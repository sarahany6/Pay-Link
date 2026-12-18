"""Reference data for the 19-table schema, built from the business rules.

Plain data only (no database code), so it can be tested without a database.
Loaded into the database by app/shared/seed.py.
"""

from app.config import RULES

VERIFICATION_LEVELS = [
    {"name": "Basic", "daily_limit": RULES.basic_daily_limit},
    {"name": "Verified", "daily_limit": RULES.verified_daily_limit},
]

# One fee rule per service, so a promotion (dates are on the rule) can target a
# single biller.
FEE_RULES = [
    {
        "name": "Electricity fixed fee",
        "fee_type": "Fixed",
        "fixed_amount": RULES.electricity_water_fee,
    },
    {
        "name": "Water fixed fee",
        "fee_type": "Fixed",
        "fixed_amount": RULES.electricity_water_fee,
    },
    {
        "name": "Mobile top-up fee",
        "fee_type": "Percentage",
        "percentage": RULES.mobile_fee_percentage,
        "minimum_fee": RULES.mobile_fee_minimum,
    },
    {
        "name": "Internet tiered fee",
        "fee_type": "Tiered",
        "tier_threshold": RULES.internet_fee_threshold,
        "low_tier_fee": RULES.internet_fee_low,
        "high_tier_fee": RULES.internet_fee_high,
    },
]

BILLERS = [
    {"name": "ElectroCo", "integration_key": "electroco"},
    {"name": "AquaCo", "integration_key": "aquaco"},
    {"name": "TopUpNet", "integration_key": "topupnet"},
]

BILLER_SERVICES = [
    {
        "biller": "ElectroCo",
        "fee_rule": "Electricity fixed fee",
        "name": "Electricity bill",
        "min_amount": RULES.min_single_payment,
        "max_amount": RULES.max_single_payment,
        "required_fields": ["meter_number"],
    },
    {
        "biller": "AquaCo",
        "fee_rule": "Water fixed fee",
        "name": "Water bill",
        "min_amount": RULES.min_single_payment,
        "max_amount": RULES.max_single_payment,
        "required_fields": ["account_number"],
    },
    {
        "biller": "TopUpNet",
        "fee_rule": "Mobile top-up fee",
        "name": "Mobile top-up",
        "min_amount": RULES.min_single_payment,
        "max_amount": RULES.max_single_payment,
        "required_fields": ["phone_number"],
    },
]

# PayLink's own accounts, the other side of FeeIncome and Commission rows.
SYSTEM_ACCOUNTS = [
    {"name": "Fee Income"},
    {"name": "Commission Payer"},
]

FRAUD_RULES = [
    {"rule_type": "BlockedAccount"},
    {
        "rule_type": "SingleAmountLimit",
        "min_amount": RULES.min_single_payment,
        "max_amount": RULES.max_single_payment,
    },
    {"rule_type": "DailyLimit"},
    {
        "rule_type": "VelocityLimit",
        "max_payments": RULES.velocity_max_payments,
        "window_seconds": RULES.velocity_window_seconds,
        "block_minutes": RULES.velocity_block_minutes,
    },
]
