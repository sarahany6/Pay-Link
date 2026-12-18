"""Verification levels: upgrade a customer to Verified (US-2) and change a
level's daily limit without a redeploy (US-24).

Added to the Accounts and Wallet module with the owner's agreement, for the
admin routes (Biller Catalog). Decisions these tests encode:
  - only a Customer can be upgraded; an unknown id or another role gives
    CustomerNotFound (the route answers 404 for both);
  - upgrading a customer who is already Verified raises AlreadyVerified,
    so an admin action is never audited twice for nothing;
  - the daily limit must be a Decimal above 0 with at most 2 places, inside
    NUMERIC(12,2); an unknown level name raises VerificationLevelNotFound;
  - both functions only flush (the route commits and audits) and return a
    frozen copy, never a model;
  - the next read of the customer's level shows the new limit (the fraud
    check reads it per payment, so nothing is cached).
"""

import dataclasses
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.modules.accounts_wallet import User, VerificationLevel
from app.modules.accounts_wallet.services import (
    AlreadyVerified,
    CustomerNotFound,
    InvalidDailyLimit,
    VerificationLevelNotFound,
    VerificationLevelLimit,
    set_daily_limit,
    upgrade_to_verified,
)
from app.modules.accounts_wallet.services.exceptions import WalletModuleError

UNKNOWN_ID = 999_999


@pytest.fixture
def verified_level(session):
    level = VerificationLevel(name="Verified", daily_limit=Decimal("30000.00"))
    session.add(level)
    session.flush()
    return level


def level_of(session, user_id):
    return session.scalar(
        select(VerificationLevel.name)
        .join(User, User.verification_level_id == VerificationLevel.id)
        .where(User.id == user_id)
    )


def test_the_new_errors_are_module_errors():
    for error in (AlreadyVerified, CustomerNotFound, InvalidDailyLimit):
        assert issubclass(error, WalletModuleError)
    assert issubclass(InvalidDailyLimit, ValueError)


# ---- upgrade_to_verified ------------------------------------------------------------------
def test_upgrade_moves_a_basic_customer_to_verified(session, customer, verified_level):
    result = upgrade_to_verified(session, customer.id)

    assert result == VerificationLevelLimit(name="Verified", daily_limit=Decimal("30000.00"))
    assert level_of(session, customer.id) == "Verified"


def test_upgrade_raises_the_customers_daily_limit(session, customer, verified_level):
    upgrade_to_verified(session, customer.id)
    session.expire_all()

    assert customer.verification_level.daily_limit == Decimal("30000.00")


def test_upgrading_a_verified_customer_again_raises_already_verified(
    session, customer, verified_level
):
    upgrade_to_verified(session, customer.id)

    with pytest.raises(AlreadyVerified):
        upgrade_to_verified(session, customer.id)


def test_upgrade_of_an_unknown_user_raises_customer_not_found(session, verified_level):
    with pytest.raises(CustomerNotFound):
        upgrade_to_verified(session, UNKNOWN_ID)


def test_upgrade_of_an_agent_raises_customer_not_found(session, agent, verified_level):
    with pytest.raises(CustomerNotFound):
        upgrade_to_verified(session, agent.id)


def test_upgrade_without_the_verified_level_raises_level_not_found(session, customer):
    with pytest.raises(VerificationLevelNotFound):
        upgrade_to_verified(session, customer.id)

    assert level_of(session, customer.id) == "Basic"


@pytest.mark.parametrize("bad", [0, -1, None, "1", True])
def test_upgrade_of_a_bad_id_raises_customer_not_found(session, verified_level, bad):
    with pytest.raises(CustomerNotFound):
        upgrade_to_verified(session, bad)


# ---- set_daily_limit ----------------------------------------------------------------------
def test_set_daily_limit_changes_the_level(session, basic_level):
    result = set_daily_limit(session, "Basic", Decimal("6000.00"))

    assert result == VerificationLevelLimit(name="Basic", daily_limit=Decimal("6000.00"))
    session.expire_all()
    assert basic_level.daily_limit == Decimal("6000.00")
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.daily_limit = Decimal("1.00")


def test_a_customers_next_read_shows_the_new_limit(session, customer):
    set_daily_limit(session, "Basic", Decimal("6000.00"))
    session.expire_all()

    assert customer.verification_level.daily_limit == Decimal("6000.00")


def test_set_daily_limit_of_an_unknown_level_raises_level_not_found(session, basic_level):
    with pytest.raises(VerificationLevelNotFound):
        set_daily_limit(session, "Gold", Decimal("6000.00"))


@pytest.mark.parametrize(
    "bad",
    [
        Decimal("0.00"),
        Decimal("-1.00"),
        Decimal("100.001"),
        Decimal("10000000000.00"),
        Decimal("NaN"),
        6000.0,
        6000,
        "6000.00",
        None,
    ],
    ids=["zero", "negative", "3 places", "too big", "NaN", "float", "int", "text", "none"],
)
def test_a_bad_daily_limit_is_refused_and_nothing_changes(session, basic_level, bad):
    with pytest.raises(InvalidDailyLimit):
        set_daily_limit(session, "Basic", bad)

    session.expire_all()
    assert basic_level.daily_limit == Decimal("5000.00")
