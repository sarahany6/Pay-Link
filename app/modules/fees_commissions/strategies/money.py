from decimal import ROUND_HALF_UP, Decimal

TWO_PLACES = Decimal("0.01")


def to_money(value):
    return Decimal(value).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
