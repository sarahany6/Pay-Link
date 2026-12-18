"""Exact decimal money helpers. Money is never a float."""

from decimal import ROUND_HALF_UP, Decimal

MONEY_QUANTUM = Decimal("0.01")


def to_money(value: Decimal | int | str) -> Decimal:
    """Return value as an exact Decimal rounded half-up to 2 places (NUMERIC(12,2))."""
    if isinstance(value, float):
        raise TypeError("money must be Decimal, int or str, never float")
    return Decimal(value).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


# The largest value a NUMERIC(12,2) column holds.
MAX_MONEY = Decimal("9999999999.99")


def money_problem(value: object, name: str, *, must_be_positive: bool = False) -> str | None:
    """Why value cannot be stored as money in NUMERIC(12,2), or None if it can.

    Money must be a finite Decimal (never float, int or text) with at most 2
    decimal places, not negative (above 0 when must_be_positive), and at most
    MAX_MONEY. Each module raises its own error with the returned message, so
    the rule is written once and the error stays the module's.
    """
    if not isinstance(value, Decimal):
        return f"{name} must be a Decimal"
    if not value.is_finite():
        return f"{name} must be a finite number"
    if value.as_tuple().exponent < -2:
        return f"{name} must have at most 2 decimal places"
    if must_be_positive and value <= 0:
        return f"{name} must be greater than 0"
    if value < 0:
        return f"{name} must not be negative"
    if value > MAX_MONEY:
        return f"{name} must be at most {MAX_MONEY}"
    return None
