"""An admin edits a fee rule without a redeploy (US-24).

The rule is replaced as a whole: its type, the values that type uses and the
promotion dates. It is checked the way the fee strategies read it
(strategy_for must find a strategy for it) and the way the fee_rules table
stores it (values not negative, at most 2 places, promotion dates together
and in order). quote_fee reads the rule from the database on every call, so
the next quote uses the new values at once, with no restart.

Transaction ownership: this function only flushes; the admin route audits
and commits.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.modules.fees_commissions.exceptions import FeeRuleNotFound, InvalidFeeRule
from app.modules.fees_commissions.models import FeeRule
from app.modules.fees_commissions.strategies import strategy_for
from app.shared.money import money_problem, to_money

# The value columns each fee type uses; the others are cleared.
FEE_TYPE_VALUES = {
    "Fixed": ("fixed_amount",),
    "Percentage": ("percentage", "minimum_fee"),
    "Tiered": ("tier_threshold", "low_tier_fee", "high_tier_fee"),
}
VALUE_COLUMNS = (
    "fixed_amount",
    "percentage",
    "minimum_fee",
    "tier_threshold",
    "low_tier_fee",
    "high_tier_fee",
)
MAX_PERCENTAGE = Decimal("100")


@dataclass(frozen=True)
class FeeRuleView:
    """A fee rule's columns after an edit (a frozen copy, never the model)."""

    id: int
    name: str
    fee_type: str
    fixed_amount: Decimal | None
    percentage: Decimal | None
    minimum_fee: Decimal | None
    tier_threshold: Decimal | None
    low_tier_fee: Decimal | None
    high_tier_fee: Decimal | None
    promotion_start: date | None
    promotion_end: date | None


def _check_values(fee_type: str, values: dict[str, Decimal | None]) -> None:
    used = FEE_TYPE_VALUES[fee_type]
    for name, value in values.items():
        if value is None:
            continue
        if name not in used:
            raise InvalidFeeRule(f"{name} is not used by a {fee_type} fee")
        problem = money_problem(value, name)
        if problem:
            raise InvalidFeeRule(problem)
    percentage = values["percentage"]
    if percentage is not None and percentage > MAX_PERCENTAGE:
        raise InvalidFeeRule(f"percentage must be at most {MAX_PERCENTAGE}")


def _check_promotion(start: date | None, end: date | None) -> None:
    if (start is None) != (end is None):
        raise InvalidFeeRule("promotion_start and promotion_end must be given together")
    if start is None:
        return
    for value in (start, end):
        if not isinstance(value, date) or isinstance(value, datetime):
            raise InvalidFeeRule("promotion_start and promotion_end must be dates")
    if end < start:
        raise InvalidFeeRule("promotion_end must not be before promotion_start")


def update_fee_rule(
    session: Session,
    fee_rule_id: int,
    *,
    fee_type: str,
    fixed_amount: Decimal | None = None,
    percentage: Decimal | None = None,
    minimum_fee: Decimal | None = None,
    tier_threshold: Decimal | None = None,
    low_tier_fee: Decimal | None = None,
    high_tier_fee: Decimal | None = None,
    promotion_start: date | None = None,
    promotion_end: date | None = None,
) -> FeeRuleView:
    """Replace the rule's type, values and promotion dates; the name is kept.

    Values the type does not use are stored as NULL. Leaving both promotion
    dates out ends any promotion. Raises InvalidFeeRule (nothing is changed)
    or FeeRuleNotFound.
    """
    if fee_type not in FEE_TYPE_VALUES:
        raise InvalidFeeRule(f"fee_type must be one of {', '.join(FEE_TYPE_VALUES)}")
    values = {
        "fixed_amount": fixed_amount,
        "percentage": percentage,
        "minimum_fee": minimum_fee,
        "tier_threshold": tier_threshold,
        "low_tier_fee": low_tier_fee,
        "high_tier_fee": high_tier_fee,
    }
    _check_values(fee_type, values)
    _check_promotion(promotion_start, promotion_end)

    columns = {
        "fee_type": fee_type,
        **{name: None if value is None else to_money(value) for name, value in values.items()},
        "promotion_start": promotion_start,
        "promotion_end": promotion_end,
    }
    try:
        strategy_for(SimpleNamespace(**columns))
    except ValueError as error:
        needed = ", ".join(FEE_TYPE_VALUES[fee_type])
        raise InvalidFeeRule(f"a {fee_type} fee needs {needed}") from error

    rule = session.get(FeeRule, fee_rule_id, with_for_update=True, populate_existing=True)
    if rule is None:
        raise FeeRuleNotFound(f"fee rule {fee_rule_id} not found")
    for name, value in columns.items():
        setattr(rule, name, value)
    session.flush()
    return FeeRuleView(
        id=rule.id,
        name=rule.name,
        fee_type=rule.fee_type,
        **{name: getattr(rule, name) for name in VALUE_COLUMNS},
        promotion_start=rule.promotion_start,
        promotion_end=rule.promotion_end,
    )
