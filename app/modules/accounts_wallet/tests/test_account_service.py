"""Customer registration: Basic level, Active status, wallet at 0.00, atomic."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.modules.accounts_wallet import LedgerEntry, User, Wallet
from app.modules.accounts_wallet.services import (
    account_service,
    get_balances,
    register_customer,
)
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateUser,
    InvalidUserData,
    VerificationLevelNotFound,
)


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def register(session, **kw):
    data = {
        "full_name": "Sara Ahmed",
        "phone_number": "01011112222",
        "email": "sara@example.com",
        "password": "TestPassword123!",
    }
    data.update(kw)
    return register_customer(session, **data)


def test_registers_a_customer_with_basic_level_and_active_status(session, basic_level):
    result = register(session)
    user = result.user
    assert user.id is not None
    assert user.role == "Customer"
    assert user.status == "Active"
    assert user.verification_level_id == basic_level.id
    assert (user.full_name, user.phone_number, user.email) == (
        "Sara Ahmed",
        "01011112222",
        "sara@example.com",
    )
    assert user.blocked_until is None
    assert user.shop_name is None
    assert user.terminal_id is None


def test_creates_one_egp_wallet_for_the_user(session, basic_level):
    result = register(session)
    assert result.wallet.id is not None
    assert result.wallet.user_id == result.user.id
    assert result.wallet.currency == "EGP"
    assert count(session, Wallet) == 1


def test_initial_balance_is_zero_because_there_are_no_ledger_movements(
    session, basic_level
):
    result = register(session)
    balances = get_balances(session, result.wallet.id)
    assert balances.available == Decimal("0.00")
    assert balances.held == Decimal("0.00")
    assert count(session, LedgerEntry) == 0


def test_text_is_trimmed(session, basic_level):
    user = register(
        session, full_name="  Sara  ", phone_number=" 0101 ", email=" a@b.com "
    ).user
    assert (user.full_name, user.phone_number, user.email) == (
        "Sara",
        "0101",
        "a@b.com",
    )


def test_two_customers_get_separate_wallets(session, basic_level):
    first = register(session)
    second = register(session, phone_number="01033334444", email="other@example.com")
    assert first.wallet.id != second.wallet.id
    assert count(session, User) == 2


def test_missing_basic_level_is_reported_and_nothing_is_created(session):
    with pytest.raises(VerificationLevelNotFound):
        register(session)
    assert count(session, User) == 0
    assert count(session, Wallet) == 0


@pytest.mark.parametrize("field", ["full_name", "phone_number", "email"])
@pytest.mark.parametrize("bad", ["", "   "])
def test_blank_fields_are_rejected(session, basic_level, field, bad):
    with pytest.raises(InvalidUserData, match="must not be blank"):
        register(session, **{field: bad})
    assert count(session, User) == 0


@pytest.mark.parametrize(
    ("field", "limit"),
    [("full_name", 100), ("phone_number", 20)],
)
def test_too_long_fields_are_rejected(session, basic_level, field, limit):
    with pytest.raises(InvalidUserData, match="at most"):
        register(session, **{field: "x" * (limit + 1)})


def test_too_long_email_is_rejected(session, basic_level):
    with pytest.raises(InvalidUserData, match="at most 150"):
        register(session, email="a" * 150 + "@x.com")


@pytest.mark.parametrize("email", ["no-at-sign", "@nothing", "nothing@"])
def test_malformed_email_is_rejected(session, basic_level, email):
    with pytest.raises(InvalidUserData, match="email"):
        register(session, email=email)


def test_non_text_fields_are_rejected(session, basic_level):
    with pytest.raises(InvalidUserData, match="must be text"):
        register(session, full_name=None)
    with pytest.raises(InvalidUserData, match="must be text"):
        register(session, phone_number=1011112222)


def test_duplicate_phone_is_rejected_and_creates_nothing_more(session, basic_level):
    register(session)
    with pytest.raises(DuplicateUser, match="phone"):
        register(session, email="different@example.com")
    assert count(session, User) == 1
    assert count(session, Wallet) == 1


def test_duplicate_email_is_rejected(session, basic_level):
    register(session)
    with pytest.raises(DuplicateUser, match="email"):
        register(session, phone_number="01099998888")
    assert count(session, User) == 1


def test_session_is_usable_after_a_rejected_registration(session, basic_level):
    register(session)
    with pytest.raises(DuplicateUser):
        register(session)
    register(session, phone_number="01055556666", email="third@example.com")
    assert count(session, User) == 2


def test_registration_is_atomic_when_wallet_creation_fails(
    session, basic_level, monkeypatch
):
    def broken_wallet(session, user):
        raise RuntimeError("wallet creation failed")

    monkeypatch.setattr(account_service, "_create_wallet", broken_wallet)
    with pytest.raises(RuntimeError, match="wallet creation failed"):
        register(session)
    # the user was flushed first, but its savepoint was rolled back
    assert count(session, User) == 0
    assert count(session, Wallet) == 0


def test_registration_works_again_after_a_failed_one(session, basic_level, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(
            account_service,
            "_create_wallet",
            lambda session, user: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        with pytest.raises(RuntimeError):
            register(session)
    result = register(session)
    assert result.wallet.user_id == result.user.id
    assert count(session, User) == 1


def test_service_does_not_commit(session, basic_level):
    register(session)
    assert session.in_transaction()
    session.rollback()  # the caller owns the transaction
    assert count(session, User) == 0
