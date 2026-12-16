"""Hold, release and settle: balances, duplicates, blocked users, atomicity and
concurrency (the concurrency tests use real committed data on the test DB)."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from app.config import seed_data
from app.modules.accounts_wallet import (
    AuditRecord,
    LedgerEntry,
    SystemAccount,
    User,
    VerificationLevel,
    Wallet,
)
from app.modules.accounts_wallet.services import (
    account_status_service,
    create_entry,
    get_balances,
    get_wallet,
    get_wallet_balances,
    get_wallet_for_user,
    hold_funds,
    ledger_service,
    record_audit,
    release_funds,
    settle_funds,
    wallet_service,
)
from app.modules.accounts_wallet.services.exceptions import (
    AccountBlocked,
    HoldAlreadyExists,
    HoldAlreadyResolved,
    HoldNotFound,
    InsufficientFunds,
    InvalidAgent,
    InvalidAmount,
    SettlementAmountMismatch,
    SystemAccountNotFound,
    WalletModuleError,
    WalletNotFound,
)
from app.modules.payment_processing.models.payment import Payment
from app.shared.auth.password import hash_password
from app.shared.database import Base
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker

D = Decimal


# ---- helpers ---------------------------------------------------------------------
def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def entries(session, **filters):
    return list(session.scalars(select(LedgerEntry).filter_by(**filters)))


def fund(session, wallet, amount="200.00"):
    audit = record_audit(session, action="TopUp", who="system:test", why="fund")
    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="TopUp",
        bucket="Available",
        amount=D(amount),
        wallet_id=wallet.id,
        top_up_method="SimulatedCard",
    )


@pytest.fixture
def test_session_factory(engine, monkeypatch):
    """Create independent sessions on the isolated test database."""
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)
    return factory


@pytest.fixture(autouse=True)
def isolate_expiration_factory(request):
    """Never let hold tests use the application SessionLocal factory."""
    if {"session", "committed", "engine"} & set(request.fixturenames):
        request.getfixturevalue("test_session_factory")


@pytest.fixture
def lazy_expiration_case(test_session_factory, make_payment_fn):
    token = uuid4().hex
    payment_number = int(token[:8], 16)

    with test_session_factory() as session:
        level = VerificationLevel(name=f"Basic-{token[:8]}", daily_limit=D("5000.00"))
        user = User(
            role="Customer",
            full_name="Lazy expiration customer",
            phone_number=f"01{int(token[:8], 16) % 1_000_000_000:09d}",
            email=f"{token}@example.com",
            password_hash="test-password-hash",
            verification_level=level,
        )
        session.add(user)
        session.flush()
        level_id = level.id
        wallet = Wallet(user_id=user.id)
        session.add(wallet)
        session.flush()
        payment = make_payment_fn(session, user.id, payment_number)
        fund(session, wallet)
        session.commit()
        user_id, wallet_id, payment_id = user.id, wallet.id, payment.id

    def set_block_state(
        *,
        status="Active",
        blocked_until=None,
        block_reason=None,
        velocity_blocked_until=None,
        velocity_block_reason=None,
    ):
        with test_session_factory() as session:
            owner = session.get(User, user_id)
            owner.status = status
            owner.blocked_until = blocked_until
            owner.block_reason = block_reason
            owner.velocity_blocked_until = velocity_blocked_until
            owner.velocity_block_reason = velocity_block_reason
            session.commit()

    case = {
        "user_id": user_id,
        "wallet_id": wallet_id,
        "payment_id": payment_id,
        "set_block_state": set_block_state,
    }
    yield case

    with test_session_factory() as session:
        ledger_audit_ids = list(
            session.scalars(
                select(LedgerEntry.audit_record_id).where(
                    LedgerEntry.wallet_id == wallet_id
                )
            ).all()
        )
        session.execute(
            delete(LedgerEntry).where(LedgerEntry.wallet_id == wallet_id)
        )
        if ledger_audit_ids:
            session.execute(
                delete(AuditRecord).where(AuditRecord.id.in_(ledger_audit_ids))
            )
        session.execute(
            delete(AuditRecord).where(AuditRecord.payment_id == payment_id)
        )
        session.execute(delete(Payment).where(Payment.id == payment_id))
        session.execute(delete(Wallet).where(Wallet.id == wallet_id))
        session.execute(delete(User).where(User.id == user_id))
        session.execute(
            delete(VerificationLevel).where(VerificationLevel.id == level_id)
        )
        session.commit()


def hold_lazy_case(session, case):
    return hold_funds(
        session,
        wallet_id=case["wallet_id"],
        payment_id=case["payment_id"],
        amount=D("50.00"),
        who="system:test",
        why="lazy expiration test",
    )


def hold(session, wallet, payment, amount="102.50"):
    return hold_funds(
        session,
        wallet_id=wallet.id,
        payment_id=payment.id,
        amount=D(amount),
        who="system:payments",
        why="payment started",
    )


def release(session, wallet, payment):
    return release_funds(
        session,
        wallet_id=wallet.id,
        payment_id=payment.id,
        who="system:payments",
        why="biller refused",
    )


def settle(session, wallet, payment, bill="100.00", fee="2.50", **kw):
    return settle_funds(
        session,
        wallet_id=wallet.id,
        payment_id=payment.id,
        bill_amount=D(bill),
        fee=D(fee),
        who="system:payments",
        why="biller confirmed",
        **kw,
    )


@pytest.fixture
def funded(session, wallet):
    fund(session, wallet, "200.00")
    return wallet


@pytest.fixture
def commission_payer(session):
    account = SystemAccount(name="Commission Payer")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def agent_wallet(session, agent):
    wallet = Wallet(user_id=agent.id)
    session.add(wallet)
    session.flush()
    return wallet


# ---- reading -----------------------------------------------------------------------
def test_get_wallet_and_balances(session, funded, customer):
    assert get_wallet(session, funded.id) is funded
    assert get_wallet_for_user(session, customer.id) is funded
    balances = get_wallet_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("200.00"), D("0.00"))


def test_missing_wallet_is_reported(session):
    for call in (get_wallet, get_wallet_for_user, get_wallet_balances):
        with pytest.raises(WalletNotFound):
            call(session, 999_999_999)


def test_system_account_names_match_the_seed_data():
    names = {row["name"] for row in seed_data.SYSTEM_ACCOUNTS}
    assert names == {
        wallet_service.FEE_INCOME_ACCOUNT,
        wallet_service.COMMISSION_PAYER_ACCOUNT,
    }


# ---- hold ----------------------------------------------------------------------------
def test_hold_moves_money_from_available_to_held(session, funded, payment):
    result = hold(session, funded, payment, "102.50")
    assert result.available_entry.amount == D("-102.50")
    assert result.available_entry.bucket == "Available"
    assert result.held_entry.amount == D("102.50")
    assert result.held_entry.bucket == "Held"
    for entry in (result.available_entry, result.held_entry):
        assert entry.entry_type == "Hold"
        assert entry.wallet_id == funded.id
        assert entry.payment_id == payment.id
    balances = get_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("97.50"), D("102.50"))


def test_hold_writes_one_audit_record_shared_by_both_rows(session, funded, payment):
    before = count(session, AuditRecord)
    result = hold(session, funded, payment)
    assert count(session, AuditRecord) == before + 1
    audit = session.get(AuditRecord, result.held_entry.audit_record_id)
    assert result.available_entry.audit_record_id == audit.id
    assert audit.action == "HoldFunds"
    assert audit.who == "system:payments"
    assert audit.why == "payment started"
    assert audit.payment_id == payment.id


def test_hold_of_the_exact_available_balance_is_allowed(session, funded, payment):
    hold(session, funded, payment, "200.00")
    balances = get_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("0.00"), D("200.00"))


def test_hold_one_cent_over_the_available_balance_is_rejected(session, funded, payment):
    audits = count(session, AuditRecord)
    with pytest.raises(InsufficientFunds):
        hold(session, funded, payment, "200.01")
    assert entries(session, payment_id=payment.id) == []
    assert count(session, AuditRecord) == audits  # no partial movement
    assert get_balances(session, funded.id).available == D("200.00")


def test_hold_on_an_empty_wallet_is_rejected(session, wallet, payment):
    with pytest.raises(InsufficientFunds):
        hold(session, wallet, payment, "5.00")


def test_held_money_cannot_be_spent_again(session, funded, payment, payment2):
    hold(session, funded, payment, "150.00")
    with pytest.raises(InsufficientFunds):
        hold(session, funded, payment2, "60.00")  # only 50.00 is available
    hold(session, funded, payment2, "50.00")


@pytest.mark.parametrize("amount", [D("0.00"), D("-5.00"), D("1.001")])
def test_hold_rejects_invalid_amounts(session, funded, payment, amount):
    with pytest.raises(InvalidAmount):
        hold_funds(
            session,
            wallet_id=funded.id,
            payment_id=payment.id,
            amount=amount,
            who="system:test",
            why="x",
        )


@pytest.mark.parametrize("amount", [100.0, 100, "100.00", None])
def test_hold_rejects_non_decimal_amounts(session, funded, payment, amount):
    with pytest.raises(InvalidAmount, match="Decimal"):
        hold_funds(
            session,
            wallet_id=funded.id,
            payment_id=payment.id,
            amount=amount,
            who="system:test",
            why="x",
        )


def test_hold_on_a_missing_wallet_is_reported(session, payment):
    with pytest.raises(WalletNotFound):
        hold_funds(
            session,
            wallet_id=999_999_999,
            payment_id=payment.id,
            amount=D("5.00"),
            who="system:test",
            why="x",
        )


def test_hold_is_rejected_for_a_blocked_user(session, funded, customer, payment):
    customer.status = "Blocked"
    session.flush()
    with pytest.raises(AccountBlocked):
        hold(session, funded, payment)
    assert get_balances(session, funded.id).held == D("0.00")


def test_expired_support_block_allows_hold_and_survives_business_rollback(
    test_session_factory, lazy_expiration_case
):
    now = datetime.now(UTC)
    lazy_expiration_case["set_block_state"](
        status="Blocked",
        blocked_until=now - timedelta(seconds=1),
        block_reason="Expired Support block",
    )
    session = test_session_factory()
    stale_owner = session.get(User, lazy_expiration_case["user_id"])
    assert stale_owner.status == "Blocked"

    result = hold_lazy_case(session, lazy_expiration_case)

    assert result.held_entry.amount == D("50.00")
    assert stale_owner.status == "Active"
    session.rollback()
    session.close()

    with test_session_factory() as verification:
        owner = verification.get(User, lazy_expiration_case["user_id"])
        assert owner.status == "Active"
        assert owner.blocked_until is None
        assert owner.block_reason is None
        assert list(
            verification.scalars(
                select(LedgerEntry).where(
                    LedgerEntry.wallet_id == lazy_expiration_case["wallet_id"],
                    LedgerEntry.entry_type == "Hold",
                )
            ).all()
        ) == []


def test_expired_velocity_block_allows_hold(
    test_session_factory, lazy_expiration_case
):
    now = datetime.now(UTC)
    lazy_expiration_case["set_block_state"](
        status="Blocked",
        velocity_blocked_until=now - timedelta(seconds=1),
        velocity_block_reason="Expired Velocity block",
    )

    with test_session_factory() as session:
        result = hold_lazy_case(session, lazy_expiration_case)
        assert result.held_entry.amount == D("50.00")
        session.rollback()


@pytest.mark.parametrize("source", ["support", "velocity"])
def test_active_block_source_still_rejects_hold(
    test_session_factory, lazy_expiration_case, source
):
    now = datetime.now(UTC)
    if source == "support":
        lazy_expiration_case["set_block_state"](
            status="Blocked",
            blocked_until=now + timedelta(minutes=5),
            block_reason="Active Support block",
        )
    else:
        lazy_expiration_case["set_block_state"](
            status="Blocked",
            velocity_blocked_until=now + timedelta(minutes=5),
            velocity_block_reason="Active Velocity block",
        )

    with test_session_factory() as session, pytest.raises(AccountBlocked):
        hold_lazy_case(session, lazy_expiration_case)


def test_expired_source_with_another_active_source_still_rejects_hold(
    test_session_factory, lazy_expiration_case
):
    now = datetime.now(UTC)
    lazy_expiration_case["set_block_state"](
        status="Blocked",
        blocked_until=now - timedelta(seconds=1),
        block_reason="Expired Support block",
        velocity_blocked_until=now + timedelta(minutes=5),
        velocity_block_reason="Active Velocity block",
    )

    with test_session_factory() as session, pytest.raises(AccountBlocked):
        hold_lazy_case(session, lazy_expiration_case)


def test_legacy_blocked_user_still_rejects_hold(
    test_session_factory, lazy_expiration_case
):
    lazy_expiration_case["set_block_state"](status="Blocked")

    with test_session_factory() as session, pytest.raises(AccountBlocked):
        hold_lazy_case(session, lazy_expiration_case)


def test_skip_expiration_still_rejects_blocked_owner(
    test_session_factory, lazy_expiration_case, monkeypatch
):
    lazy_expiration_case["set_block_state"](status="Blocked")

    def fail_expiration(user_id):
        raise AssertionError("expiration must be skipped")

    monkeypatch.setattr(wallet_service, "expire_user_blocks", fail_expiration)

    with test_session_factory() as session:
        with pytest.raises(AccountBlocked):
            hold_funds(
                session,
                wallet_id=lazy_expiration_case["wallet_id"],
                payment_id=lazy_expiration_case["payment_id"],
                amount=D("50.00"),
                who="system:test",
                why="skip expiration test",
                expire_blocks=False,
            )


def test_active_user_can_still_hold_normally(
    test_session_factory, lazy_expiration_case
):
    with test_session_factory() as session:
        result = hold_lazy_case(session, lazy_expiration_case)
        assert result.held_entry.amount == D("50.00")
        assert get_balances(session, lazy_expiration_case["wallet_id"]).held == D(
            "50.00"
        )
        session.rollback()


def test_expiration_failure_prevents_wallet_lock_and_hold(
    test_session_factory, lazy_expiration_case, monkeypatch
):
    lock_calls = []

    def fail_expiration(user_id):
        assert user_id == lazy_expiration_case["user_id"]
        raise RuntimeError("expiration unavailable")

    def track_wallet_lock(*args, **kwargs):
        lock_calls.append((args, kwargs))
        raise AssertionError("wallet must not be locked after expiration fails")

    monkeypatch.setattr(wallet_service, "expire_user_blocks", fail_expiration)
    monkeypatch.setattr(wallet_service, "lock_wallets", track_wallet_lock)

    with test_session_factory() as session, pytest.raises(
        RuntimeError, match="expiration unavailable"
    ):
        hold_lazy_case(session, lazy_expiration_case)

    assert lock_calls == []


def test_a_second_hold_for_the_same_payment_is_rejected(session, funded, payment):
    hold(session, funded, payment, "50.00")
    with pytest.raises(HoldAlreadyExists):
        hold(session, funded, payment, "50.00")
    assert get_balances(session, funded.id).held == D("50.00")


def test_a_hold_cannot_be_repeated_after_it_was_released(session, funded, payment):
    hold(session, funded, payment)
    release(session, funded, payment)
    with pytest.raises(HoldAlreadyExists):
        hold(session, funded, payment)


def test_failed_hold_writes_leave_no_partial_movement(
    session, funded, payment, monkeypatch
):
    real = ledger_service.create_entry
    calls = []

    def fail_on_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger_service, "create_entry", fail_on_second)
    ledger_rows, audits = count(session, LedgerEntry), count(session, AuditRecord)
    with pytest.raises(RuntimeError):
        hold(session, funded, payment)
    assert count(session, LedgerEntry) == ledger_rows
    assert count(session, AuditRecord) == audits


# ---- release -------------------------------------------------------------------------------
def test_release_returns_the_held_money_to_available(session, funded, payment):
    hold(session, funded, payment, "102.50")
    result = release(session, funded, payment)
    assert result.available_entry.amount == D("102.50")
    assert result.held_entry.amount == D("-102.50")
    assert result.available_entry.entry_type == "Release"
    balances = get_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("200.00"), D("0.00"))


def test_release_has_its_own_audit_record(session, funded, payment):
    hold(session, funded, payment)
    result = release(session, funded, payment)
    audit = session.get(AuditRecord, result.held_entry.audit_record_id)
    assert result.available_entry.audit_record_id == audit.id
    assert audit.action == "ReleaseFunds"
    assert audit.why == "biller refused"
    assert audit.payment_id == payment.id


def test_second_release_is_rejected_and_writes_nothing(session, funded, payment):
    hold(session, funded, payment)
    release(session, funded, payment)
    rows, audits = count(session, LedgerEntry), count(session, AuditRecord)
    with pytest.raises(HoldAlreadyResolved):
        release(session, funded, payment)
    assert count(session, LedgerEntry) == rows
    assert count(session, AuditRecord) == audits
    assert get_balances(session, funded.id).available == D("200.00")


def test_release_without_a_hold_is_rejected(session, funded, payment):
    with pytest.raises(HoldNotFound):
        release(session, funded, payment)


def test_release_on_a_missing_wallet_is_reported(session, payment):
    with pytest.raises(WalletNotFound):
        release_funds(
            session, wallet_id=999_999_999, payment_id=payment.id, who="s", why="x"
        )


def test_release_after_settlement_is_rejected(session, funded, payment, system_account):
    hold(session, funded, payment)
    settle(session, funded, payment)
    with pytest.raises(HoldAlreadyResolved):
        release(session, funded, payment)


def test_a_blocked_owner_can_still_have_a_hold_released(
    session, funded, customer, payment
):
    hold(session, funded, payment)
    customer.status = "Blocked"
    session.flush()
    release(session, funded, payment)
    assert get_balances(session, funded.id).available == D("200.00")


def test_release_only_touches_its_own_payment(session, funded, payment, payment2):
    hold(session, funded, payment, "50.00")
    hold(session, funded, payment2, "30.00")
    release(session, funded, payment)
    balances = get_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("170.00"), D("30.00"))


# ---- settle --------------------------------------------------------------------------------
def test_settle_charges_the_held_amount_and_credits_fee_income(
    session, funded, payment, system_account
):
    hold(session, funded, payment, "102.50")
    result = settle(session, funded, payment)
    assert result.charge.entry_type == "Charge"
    assert result.charge.bucket == "Held"
    assert result.charge.amount == D("-102.50")
    assert result.charge.wallet_id == funded.id
    assert result.fee_income.entry_type == "FeeIncome"
    assert result.fee_income.amount == D("2.50")
    assert result.fee_income.system_account_id == system_account.id
    assert result.fee_income.wallet_id is None
    assert result.commission_credit is None
    assert result.commission_debit is None
    balances = get_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("97.50"), D("0.00"))


def test_settle_rows_share_one_audit_record(session, funded, payment, system_account):
    hold(session, funded, payment)
    result = settle(session, funded, payment)
    audit = session.get(AuditRecord, result.charge.audit_record_id)
    assert result.fee_income.audit_record_id == audit.id
    assert audit.action == "SettleFunds"
    assert audit.payment_id == payment.id


def test_settle_with_an_agent_commission(
    session, funded, payment, system_account, commission_payer, agent, agent_wallet
):
    hold(session, funded, payment)
    result = settle(session, funded, payment, agent_id=agent.id, commission=D("1.00"))
    credit, debit = result.commission_credit, result.commission_debit
    assert credit.entry_type == debit.entry_type == "Commission"
    assert credit.amount == D("1.00")
    assert credit.wallet_id == agent_wallet.id
    assert debit.amount == D("-1.00")
    assert debit.system_account_id == commission_payer.id
    assert credit.agent_id is None  # agent_id is only for AgentCash top-ups
    assert credit.audit_record_id == result.charge.audit_record_id
    assert get_balances(session, agent_wallet.id).available == D("1.00")
    assert get_balances(session, funded.id).available == D("97.50")


def test_settle_with_zero_fee_writes_no_fee_or_commission_rows(
    session, funded, payment
):
    hold(session, funded, payment, "100.00")
    result = settle(session, funded, payment, fee="0.00")
    assert result.fee_income is None
    assert result.commission_credit is None
    assert [e.entry_type for e in entries(session, payment_id=payment.id)].count(
        "FeeIncome"
    ) == 0
    assert get_balances(session, funded.id).held == D("0.00")


def test_second_settlement_is_rejected_and_writes_nothing(
    session, funded, payment, system_account
):
    hold(session, funded, payment)
    settle(session, funded, payment)
    rows, audits = count(session, LedgerEntry), count(session, AuditRecord)
    with pytest.raises(HoldAlreadyResolved):
        settle(session, funded, payment)
    assert count(session, LedgerEntry) == rows
    assert count(session, AuditRecord) == audits


def test_settle_after_release_is_rejected(session, funded, payment, system_account):
    hold(session, funded, payment)
    release(session, funded, payment)
    with pytest.raises(HoldAlreadyResolved):
        settle(session, funded, payment)


def test_settle_without_a_hold_is_rejected(session, funded, payment, system_account):
    with pytest.raises(HoldNotFound):
        settle(session, funded, payment)


@pytest.mark.parametrize(("bill", "fee"), [("100.00", "2.49"), ("100.01", "2.50")])
def test_settle_amount_must_equal_the_held_amount(
    session, funded, payment, system_account, bill, fee
):
    hold(session, funded, payment, "102.50")
    rows = count(session, LedgerEntry)
    with pytest.raises(SettlementAmountMismatch):
        settle(session, funded, payment, bill=bill, fee=fee)
    assert count(session, LedgerEntry) == rows
    assert get_balances(session, funded.id).held == D("102.50")


@pytest.mark.parametrize(
    ("bill", "fee", "commission"),
    [
        ("0.00", "2.50", "0.00"),
        ("100.00", "-1.00", "0.00"),
        ("100.00", "2.50", "-1.00"),
        ("100.00", "2.50", "2.51"),  # commission cannot exceed the fee
        ("100.001", "2.50", "0.00"),
    ],
)
def test_settle_rejects_invalid_amounts(
    session, funded, payment, system_account, bill, fee, commission
):
    hold(session, funded, payment)
    with pytest.raises(InvalidAmount):
        settle(session, funded, payment, bill=bill, fee=fee, commission=D(commission))


def test_settle_rejects_float_amounts(session, funded, payment):
    with pytest.raises(InvalidAmount, match="Decimal"):
        settle_funds(
            session,
            wallet_id=funded.id,
            payment_id=payment.id,
            bill_amount=100.0,
            fee=D("2.50"),
            who="s",
            why="x",
        )


def test_commission_needs_an_agent(session, funded, payment, system_account):
    hold(session, funded, payment)
    with pytest.raises(InvalidAgent, match="agent_id is required"):
        settle(session, funded, payment, commission=D("1.00"))


def test_the_commission_user_must_be_an_agent(
    session, funded, payment, system_account, commission_payer, other_wallet
):
    hold(session, funded, payment)
    customer_id = session.get(Wallet, other_wallet.id).user_id
    with pytest.raises(InvalidAgent, match="not an agent"):
        settle(session, funded, payment, agent_id=customer_id, commission=D("1.00"))
    with pytest.raises(InvalidAgent):
        settle(session, funded, payment, agent_id=999_999_999, commission=D("1.00"))


def test_the_agent_needs_a_wallet(
    session, funded, payment, system_account, commission_payer, agent
):
    hold(session, funded, payment)
    with pytest.raises(WalletNotFound):
        settle(session, funded, payment, agent_id=agent.id, commission=D("1.00"))
    assert get_balances(session, funded.id).held == D("102.50")


def test_missing_system_accounts_are_reported(session, funded, payment):
    hold(session, funded, payment)
    with pytest.raises(SystemAccountNotFound, match="Fee Income"):
        settle(session, funded, payment)


def test_failed_settlement_leaves_no_partial_movement(
    session, funded, payment, system_account, monkeypatch
):
    hold(session, funded, payment)
    real = ledger_service.create_entry
    calls = []

    def fail_on_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:  # Charge written, FeeIncome fails
            raise RuntimeError("boom")
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger_service, "create_entry", fail_on_second)
    rows, audits = count(session, LedgerEntry), count(session, AuditRecord)
    with pytest.raises(RuntimeError):
        settle(session, funded, payment)
    assert count(session, LedgerEntry) == rows
    assert count(session, AuditRecord) == audits
    balances = get_balances(session, funded.id)
    assert (balances.available, balances.held) == (D("97.50"), D("102.50"))


def test_services_do_not_commit(session, funded, payment):
    hold(session, funded, payment)
    assert session.in_transaction()


# ---- concurrency (real committed data, separate connections) ---------------------------
def reset(engine):
    names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def committed(engine, make_payment_fn):
    """A funded wallet (200.00) and two payments, committed for real."""
    reset(engine)
    with Session(engine) as s:
        level = VerificationLevel(name="Basic", daily_limit=D("5000.00"))
        s.add(level)
        s.flush()
        user = User(
            password_hash=hash_password("TestPassword123!"),
            role="Customer",
            full_name="Concurrent Customer",
            phone_number="01000000009",
            email="concurrent@example.com",
            verification_level_id=level.id,
        )
        s.add(user)
        s.flush()
        wallet = Wallet(user_id=user.id)
        s.add_all([wallet, SystemAccount(name="Fee Income")])
        s.flush()
        fund(s, wallet, "200.00")
        p1 = make_payment_fn(s, user.id, 1)
        p2 = make_payment_fn(s, user.id, 2)
        s.commit()
        ids = {"wallet": wallet.id, "p1": p1.id, "p2": p2.id}
    yield ids
    reset(engine)


def run_parallel(engine, jobs):
    """Run each job in its own session/connection at the same moment."""
    barrier = threading.Barrier(len(jobs))

    def worker(job):
        with Session(engine, expire_on_commit=False) as s:
            barrier.wait()
            try:
                result = job(s)
                s.commit()
                return ("ok", result)
            except WalletModuleError as exc:
                s.rollback()
                return ("error", exc)

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(worker, jobs))


def outcomes(results):
    return sorted(type(r).__name__ if kind == "error" else "ok" for kind, r in results)


def balances_of(engine, wallet_id):
    with Session(engine) as s:
        return get_balances(s, wallet_id)


def hold_job(wallet_id, payment_id, amount):
    return lambda s: hold_funds(
        s,
        wallet_id=wallet_id,
        payment_id=payment_id,
        amount=D(amount),
        who="system:test",
        why="concurrent",
    )


def test_concurrent_holds_never_spend_more_than_the_available_balance(
    engine, committed
):
    w = committed["wallet"]
    results = run_parallel(
        engine,
        [
            hold_job(w, committed["p1"], "150.00"),
            hold_job(w, committed["p2"], "150.00"),
        ],
    )
    assert outcomes(results) == ["InsufficientFunds", "ok"]
    balances = balances_of(engine, w)
    assert (balances.available, balances.held) == (D("50.00"), D("150.00"))


def test_concurrent_holds_for_the_same_payment_hold_once(engine, committed):
    w = committed["wallet"]
    results = run_parallel(
        engine, [hold_job(w, committed["p1"], "30.00") for _ in range(4)]
    )
    assert outcomes(results) == ["HoldAlreadyExists"] * 3 + ["ok"]
    balances = balances_of(engine, w)
    assert (balances.available, balances.held) == (D("170.00"), D("30.00"))


def test_concurrent_releases_release_once(engine, committed):
    w, p1 = committed["wallet"], committed["p1"]
    run_parallel(engine, [hold_job(w, p1, "100.00")])
    job = lambda s: release_funds(
        s, wallet_id=w, payment_id=p1, who="system:test", why="concurrent"
    )
    results = run_parallel(engine, [job, job, job])
    assert outcomes(results) == ["HoldAlreadyResolved"] * 2 + ["ok"]
    balances = balances_of(engine, w)
    assert (balances.available, balances.held) == (D("200.00"), D("0.00"))


def test_concurrent_release_and_settle_resolve_the_hold_once(engine, committed):
    w, p1 = committed["wallet"], committed["p1"]
    run_parallel(engine, [hold_job(w, p1, "102.50")])
    release_job = lambda s: release_funds(
        s, wallet_id=w, payment_id=p1, who="system:test", why="concurrent"
    )
    settle_job = lambda s: settle_funds(
        s,
        wallet_id=w,
        payment_id=p1,
        bill_amount=D("100.00"),
        fee=D("2.50"),
        who="system:test",
        why="concurrent",
    )
    results = run_parallel(engine, [release_job, settle_job])
    assert outcomes(results) == ["HoldAlreadyResolved", "ok"]
    with Session(engine) as s:
        types = {e.entry_type for e in entries(s, payment_id=p1)}
        assert types in ({"Hold", "Release"}, {"Hold", "Charge", "FeeIncome"})
        assert get_balances(s, w).held == D("0.00")
