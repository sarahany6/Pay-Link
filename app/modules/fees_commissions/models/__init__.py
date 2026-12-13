"""Fees and Commissions models.

Importing this package registers both tables on the shared Base.metadata.
"""

from app.modules.fees_commissions.models.commission import Commission
from app.modules.fees_commissions.models.fee_rule import FeeRule

__all__ = [
    "Commission",
    "FeeRule",
]
