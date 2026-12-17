"""Verification levels: upgrade a customer to Verified (US-2) and change a
level's daily limit without a redeploy (US-24).

Used by the admin routes (Biller Catalog). The fraud check reads the
customer's level and its daily_limit for every payment, so a change here
applies to the next payment.

Transaction ownership: these functions only flush; the caller audits and
commits. The changed row is locked (SELECT ... FOR UPDATE), so two admins
changing the same row at the same time run one after the other.
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import User, VerificationLevel
from app.modules.accounts_wallet.services.exceptions import (
    AlreadyVerified,
    CustomerNotFound,
    InvalidDailyLimit,
    VerificationLevelNotFound,
)
from app.shared.money import money_problem, to_money

CUSTOMER_ROLE = "Customer"
VERIFIED_LEVEL = "Verified"
MAX_ID = 2**63 - 1  # users.id BIGINT


@dataclass(frozen=True)
class VerificationLevelLimit:
    """A level's name and daily limit (a frozen copy, never the model)."""

    name: str
    daily_limit: Decimal


def _find_level(session: Session, name: str, *, for_update: bool = False) -> VerificationLevel:
    statement = select(VerificationLevel).where(VerificationLevel.name == name)
    if for_update:
        statement = statement.with_for_update()
    level = session.scalars(statement.execution_options(populate_existing=True)).first()
    if level is None:
        raise VerificationLevelNotFound(f"verification level {name!r} not found")
    return level


def upgrade_to_verified(session: Session, user_id: int) -> VerificationLevelLimit:
    """Move a customer to the Verified level and return that level.

    Raises CustomerNotFound (unknown id, or not a Customer), AlreadyVerified,
    or VerificationLevelNotFound if the Verified level is not seeded.
    """
    if not isinstance(user_id, int) or isinstance(user_id, bool) or not 0 < user_id <= MAX_ID:
        raise CustomerNotFound(f"customer {user_id!r} not found")
    customer = session.scalars(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if customer is None or customer.role != CUSTOMER_ROLE:
        raise CustomerNotFound(f"customer {user_id} not found")

    level = _find_level(session, VERIFIED_LEVEL)
    if customer.verification_level_id == level.id:
        raise AlreadyVerified(f"customer {user_id} is already verified")
    customer.verification_level_id = level.id
    session.flush()
    return VerificationLevelLimit(name=level.name, daily_limit=level.daily_limit)


def set_daily_limit(
    session: Session, level_name: str, daily_limit: Decimal
) -> VerificationLevelLimit:
    """Change the level's daily limit and return the level as stored.

    Raises InvalidDailyLimit (nothing is changed) or VerificationLevelNotFound.
    """
    problem = money_problem(daily_limit, "daily_limit", must_be_positive=True)
    if problem:
        raise InvalidDailyLimit(problem)
    level = _find_level(session, level_name, for_update=True)
    level.daily_limit = to_money(daily_limit)
    session.flush()
    return VerificationLevelLimit(name=level.name, daily_limit=level.daily_limit)
