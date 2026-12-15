"""Fees and Commissions module: fee rules, fee quotes and agent commissions.

Public interface: the models, quote_fee (with its FeeQuote result),
record_commission and the module's errors. The fee strategies and the
commission calculator are internal building blocks used by quote_fee.
"""

from app.modules.fees_commissions.commission_service import record_commission
from app.modules.fees_commissions.exceptions import (
    CommissionAlreadyRecorded,
    FeeRuleNotFound,
    FeesCommissionsError,
    InvalidCommission,
)
from app.modules.fees_commissions.fee_service import FeeQuote, quote_fee
from app.modules.fees_commissions.models import Commission, FeeRule

__all__ = [
    "Commission",
    "CommissionAlreadyRecorded",
    "FeeQuote",
    "FeeRule",
    "FeeRuleNotFound",
    "FeesCommissionsError",
    "InvalidCommission",
    "quote_fee",
    "record_commission",
]
