"""Fees and Commissions module: fee rules, fee quotes and agent commissions.

Public interface: the models, quote_fee (with its FeeQuote result) and the
FeeRuleNotFound error. The fee strategies and the commission calculator are
internal building blocks used by quote_fee.
"""

from app.modules.fees_commissions.exceptions import FeeRuleNotFound
from app.modules.fees_commissions.fee_service import FeeQuote, quote_fee
from app.modules.fees_commissions.models import Commission, FeeRule

__all__ = [
    "Commission",
    "FeeQuote",
    "FeeRule",
    "FeeRuleNotFound",
    "quote_fee",
]
