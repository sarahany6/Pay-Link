"""Fees and Commissions module: fee rules, fee quotes and agent commissions.

Public interface: the models, quote_fee (with its FeeQuote result),
calculate_commission, record_commission, the admin's update_fee_rule (with
its FeeRuleView result), commission_amounts_for_payments for the admin daily
totals, and the module's errors. The fee strategies are internal building
blocks used by quote_fee and update_fee_rule.
"""

from app.modules.fees_commissions.commission_calculator import calculate_commission
from app.modules.fees_commissions.commission_service import record_commission
from app.modules.fees_commissions.exceptions import (
    CommissionAlreadyRecorded,
    FeeRuleNotFound,
    FeesCommissionsError,
    InvalidCommission,
    InvalidFeeRule,
)
from app.modules.fees_commissions.fee_rule_admin import FeeRuleView, update_fee_rule
from app.modules.fees_commissions.fee_service import FeeQuote, quote_fee
from app.modules.fees_commissions.models import Commission, FeeRule
from app.modules.fees_commissions.queries import commission_amounts_for_payments

__all__ = [
    "Commission",
    "CommissionAlreadyRecorded",
    "FeeQuote",
    "FeeRule",
    "FeeRuleNotFound",
    "FeeRuleView",
    "FeesCommissionsError",
    "InvalidCommission",
    "InvalidFeeRule",
    "calculate_commission",
    "commission_amounts_for_payments",
    "quote_fee",
    "record_commission",
    "update_fee_rule",
]
