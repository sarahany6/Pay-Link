"""Fee quote: the service fee and the agent commission for one bill payment.

The money is calculated by the existing pure functions: calculate_fee (the
Strategy pattern in strategies/fee_strategies.py, with the promotion
override) and calculate_commission (commission_calculator.py). This service
only loads the fee rule from the database and calls them.

Read only: nothing is written, so there is nothing to flush or commit.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.modules.fees_commissions.commission_calculator import calculate_commission
from app.modules.fees_commissions.exceptions import FeeRuleNotFound
from app.modules.fees_commissions.models import FeeRule
from app.modules.fees_commissions.strategies import calculate_fee, is_promotion_active

NO_COMMISSION = Decimal("0.00")


@dataclass(frozen=True)
class FeeQuote:
    """The result of quote_fee. Frozen: a quote cannot be changed after it is made."""

    fee: Decimal
    commission: Decimal
    promotion_applied: bool


def quote_fee(
    session: Session,
    *,
    fee_rule_id: int,
    bill_amount: Decimal,
    today: date,
    has_agent: bool = False,
) -> FeeQuote:
    """Return the fee and the agent commission for a bill amount under a fee rule.

    The rule is read from the database on every call (populate_existing), so a
    rule changed since an earlier call is used as it is now, not as it was.
    The commission is only calculated for an agent payment; it is 0.00 without
    an agent, and also 0.00 when the fee is 0.00 (any rate of 0.00 is 0.00).

    Raises FeeRuleNotFound if no rule has this id, and the errors of
    calculate_fee for a bad bill_amount (TypeError for a float, ValueError for
    zero or less).
    """
    rule = session.get(FeeRule, fee_rule_id, populate_existing=True)
    if rule is None:
        raise FeeRuleNotFound(f"fee rule {fee_rule_id} not found")

    fee = calculate_fee(rule, bill_amount, today)
    commission = calculate_commission(fee) if has_agent else NO_COMMISSION
    return FeeQuote(
        fee=fee,
        commission=commission,
        promotion_applied=is_promotion_active(rule, today),
    )
