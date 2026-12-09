"""Agent commission calculation. Pure logic: no database access."""

from decimal import Decimal

from app.config import RULES
from app.shared.money import to_money


def calculate_commission(
    fee: Decimal, rate_percent: Decimal = RULES.agent_commission_rate
) -> Decimal:
    """Commission = rate percent of the service fee, rounded half-up to 2 places.

    A result of 0.00 means there is no commission: the ledger forbids zero
    amounts, so the caller writes no Commission rows and no commissions row.
    """
    if isinstance(fee, float):
        raise TypeError("fee must be Decimal, never float")
    if fee < 0:
        raise ValueError("fee cannot be negative")
    return to_money(fee * rate_percent / Decimal(100))
