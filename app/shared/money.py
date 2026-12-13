"""Exact decimal money helpers. Money is never a float."""

from decimal import ROUND_HALF_UP, Decimal

MONEY_QUANTUM = Decimal("0.01")


def to_money(value: Decimal | int | str) -> Decimal:
    """Return value as an exact Decimal rounded half-up to 2 places (NUMERIC(12,2))."""
    if isinstance(value, float):
        raise TypeError("money must be Decimal, int or str, never float")
    return Decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
