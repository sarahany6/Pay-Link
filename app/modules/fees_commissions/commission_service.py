"""Commission recording: the commissions row of one completed agent payment.

The payment flow calls record_commission after the wallet has written the
commission's ledger rows. payment_id, agent_id and ledger_entry_id are plain
ids: no model or service of another module is imported here. ledger_entry_id
is the agent's credit row (SettlementResult.commission_credit in the wallet).

Every argument is checked before the database is touched. The row is flushed,
never committed: the caller commits or rolls back.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import RULES
from app.modules.fees_commissions.exceptions import (
    CommissionAlreadyRecorded,
    InvalidCommission,
)
from app.modules.fees_commissions.models import Commission

MAX_AMOUNT = Decimal("9999999999.99")  # the largest NUMERIC(12,2) value
MAX_RATE = Decimal("100")  # rate is a percent; the table checks 0 to 100


def _require_decimal(name: str, value: Any) -> None:
    """Refuse anything but a finite Decimal with at most 2 decimal places.

    NUMERIC(.., 2) would silently round a third place, so it is refused here.
    """
    # bool is a subclass of int, but it is not a Decimal either way.
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidCommission(f"{name} must be a finite Decimal (never float)")
    # normalize() drops trailing zeros, so 1.000 is fine but 1.005 is not.
    if value.normalize().as_tuple().exponent < -2:
        raise InvalidCommission(f"{name} must have at most 2 decimal places")


def _require_amount(amount: Any) -> None:
    _require_decimal("amount", amount)
    if amount <= 0:
        # the ledger forbids zero amounts, so a zero commission has no credit row
        raise InvalidCommission("amount must be greater than zero")
    if amount > MAX_AMOUNT:
        raise InvalidCommission(f"amount must not be more than {MAX_AMOUNT}")


def _require_rate(rate: Any) -> None:
    _require_decimal("rate", rate)
    if not 0 <= rate <= MAX_RATE:
        raise InvalidCommission(f"rate must be between 0 and {MAX_RATE}")


def _require_timezone_aware(credited_at: Any) -> None:
    # a date is not a datetime; utcoffset() is None for a naive datetime
    if not isinstance(credited_at, datetime) or credited_at.utcoffset() is None:
        raise InvalidCommission("credited_at must be a timezone-aware datetime")


def record_commission(
    session: Session,
    *,
    payment_id: int,
    agent_id: int,
    ledger_entry_id: int,
    amount: Decimal,
    credited_at: datetime,
    rate: Decimal = RULES.agent_commission_rate,
) -> Commission:
    """Store the commission of one payment and flush it (the caller commits).

    Raises InvalidCommission for a bad amount (not above 0, more than 2
    places, not a Decimal), rate (not 0 to 100) or credited_at (naive or not a
    datetime), and CommissionAlreadyRecorded if the payment already has a
    commission or the ledger row is already used by one. Nothing is written
    when it raises. An unknown id is refused by the database's foreign keys
    (IntegrityError at the flush).
    """
    _require_amount(amount)
    _require_rate(rate)
    _require_timezone_aware(credited_at)

    existing = session.scalar(
        select(Commission.id)
        .where(
            or_(
                Commission.payment_id == payment_id,
                Commission.ledger_entry_id == ledger_entry_id,
            )
        )
        .limit(1)
    )
    if existing is not None:
        raise CommissionAlreadyRecorded(
            f"payment {payment_id} or ledger entry {ledger_entry_id} "
            "already has a commission"
        )

    commission = Commission(
        payment_id=payment_id,
        agent_id=agent_id,
        ledger_entry_id=ledger_entry_id,
        rate=rate,
        amount=amount,
        credited_at=credited_at,
    )
    session.add(commission)
    session.flush()
    return commission
