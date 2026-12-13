
"""Ledger: append-only entries, SUM balances, Decimal money, idempotency keys."""

from datetime import UTC, datetime, tzinfo
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.modules.accounts_wallet import LedgerEntry, Wallet
from app.modules.accounts_wallet.services import (
    clean_idempotency_key,
    create_entry,
    entry_types_for_payment,
    find_entry_by_key,
    get_balances,
    get_held_for_payment,
)
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateIdempotencyKey,
    InvalidLedgerEntry,
    LedgerAppendOnlyError,
    LedgerEntryError,
)

D = Decimal


class NoOffsetTZ(tzinfo):
    """A tzinfo object that deliberately has no UTC offset."""

    def utcoffset(self, dt):
        return None

    def dst(self, dt):
        return None


def count(session):
    return session.scalar(select(func.count()).select_from(LedgerEntry))


def top_up(session, wallet, audit, amount="100.00", **kw):
    data = {
        "audit_record_id": audit.id,
        "entry_type": "TopUp",
        "bucket": "Available",
        "amount": D(amount) if isinstance(amount, str) else amount,
        "wallet_id": wallet.id,
        "top_up_method": "SimulatedCard",
    }
    data.update(kw)
    return create_entry(session, **data)


def hold(session, wallet, audit, payment, amount="102.50"):
    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Hold",
        bucket="Available",
        amount=-D(amount),
        wallet_id=wallet.id,
        payment_id=payment.id,
    )
    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Hold",
        bucket="Held",
        amount=D(amount),
        wallet_id=wallet.id,
        payment_id=payment.id,
    )


def create_agent_wallet(session, agent):
    """Create a wallet owned by the Agent fixture."""
    agent_wallet = Wallet(user_id=agent.id)
    session.add(agent_wallet)
    session.flush()
    return agent_wallet


# ---- creating entries ---------------------------------------------------------


def test_creates_a_topup_entry(session, wallet, audit):
    entry = top_up(session, wallet, audit, "100.00")
    assert entry.id is not None
    assert (entry.entry_type, entry.bucket) == ("TopUp", "Available")
    assert entry.amount == D("100.00")
    assert entry.wallet_id == wallet.id
    assert entry.system_account_id is None
    assert entry.audit_record_id == audit.id
    assert entry.top_up_method == "SimulatedCard"
    assert entry.created_at.tzinfo is not None
    assert entry.created_at.utcoffset() is not None


def test_agent_cash_topup_records_the_agent(session, wallet, agent, audit):
    entry = top_up(
        session,
        wallet,
        audit,
        top_up_method="AgentCash",
        agent_id=agent.id,
    )
    assert entry.agent_id == agent.id


def test_system_account_entries(session, system_account, agent, audit):
    agent_wallet = create_agent_wallet(session, agent)

    fee = create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="FeeIncome",
        bucket="Available",
        amount=D("2.50"),
        system_account_id=system_account.id,
    )
    assert fee.wallet_id is None
    assert fee.system_account_id == system_account.id

    # Positive Commission credits an Agent wallet.
    agent_commission = create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Commission",
        bucket="Available",
        amount=D("1.00"),
        wallet_id=agent_wallet.id,
    )

    # Negative Commission debits a system account.
    system_commission = create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Commission",
        bucket="Available",
        amount=D("-1.00"),
        system_account_id=system_account.id,
    )

    assert agent_commission.wallet_id == agent_wallet.id
    assert system_commission.system_account_id == system_account.id
    assert count(session) == 3


def test_commission_rejects_negative_amount_on_agent_wallet(
    session, agent, system_account, audit
):
    agent_wallet = create_agent_wallet(session, agent)

    with pytest.raises(InvalidLedgerEntry, match="must be positive"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="Commission",
            bucket="Available",
            amount=D("-1.00"),
            wallet_id=agent_wallet.id,
        )

    assert count(session) == 0


def test_commission_rejects_positive_amount_on_system_account(
    session, system_account, audit
):
    with pytest.raises(InvalidLedgerEntry, match="must be negative"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="Commission",
            bucket="Available",
            amount=D("1.00"),
            system_account_id=system_account.id,
        )

    assert count(session) == 0


def test_commission_rejects_customer_wallet(
    session, wallet, audit
):
    with pytest.raises(InvalidLedgerEntry, match="Agent"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="Commission",
            bucket="Available",
            amount=D("1.00"),
            wallet_id=wallet.id,
        )

    assert count(session) == 0


def test_commission_rejects_negative_amount_on_customer_wallet(
    session, wallet, audit
):
    # The invalid sign is rejected before the Agent ownership query.
    with pytest.raises(InvalidLedgerEntry, match="must be positive"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="Commission",
            bucket="Available",
            amount=D("-1.00"),
            wallet_id=wallet.id,
        )

    assert count(session) == 0


def test_explicit_created_at_is_kept(session, wallet, audit):
    when = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    assert top_up(session, wallet, audit, created_at=when).created_at == when


def test_naive_created_at_is_rejected(session, wallet, audit):
    with pytest.raises(InvalidLedgerEntry, match="timezone-aware"):
        top_up(
            session,
            wallet,
            audit,
            created_at=datetime(2026, 12, 1, 10, 0),
        )


def test_created_at_with_tzinfo_but_no_utc_offset_is_rejected(
    session, wallet, audit
):
    when = datetime(2026, 12, 1, 10, 0, tzinfo=NoOffsetTZ())

    with pytest.raises(InvalidLedgerEntry, match="timezone-aware"):
        top_up(session, wallet, audit, created_at=when)


# ---- balances: SUM over the ledger -----------------------------------------------


def test_new_wallet_balance_is_zero(session, wallet):
    balances = get_balances(session, wallet.id)
    assert balances.available == D("0.00")
    assert balances.held == D("0.00")


def test_available_and_held_are_calculated_separately(
    session, wallet, audit, payment
):
    top_up(session, wallet, audit, "200.00")
    hold(session, wallet, audit, payment, "102.50")

    balances = get_balances(session, wallet.id)
    assert balances.available == D("97.50")
    assert balances.held == D("102.50")


def test_balances_use_exact_decimal_arithmetic(session, wallet, audit):
    for amount in ("0.10", "0.20", "0.01", "0.01", "0.01"):
        top_up(session, wallet, audit, amount)

    balances = get_balances(session, wallet.id)
    assert balances.available == D("0.33")
    assert isinstance(balances.available, Decimal)
    assert balances.available.as_tuple().exponent == -2
    assert balances.held.as_tuple().exponent == -2


def test_balances_do_not_mix_wallets_or_system_accounts(
    session, wallet, other_wallet, system_account, audit
):
    top_up(session, wallet, audit, "50.00")
    top_up(session, other_wallet, audit, "70.00")

    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="FeeIncome",
        bucket="Available",
        amount=D("2.50"),
        system_account_id=system_account.id,
    )

    assert get_balances(session, wallet.id).available == D("50.00")
    assert get_balances(session, other_wallet.id).available == D("70.00")


def test_balance_is_the_sum_not_a_stored_column():
    assert not hasattr(LedgerEntry, "balance")
    assert not hasattr(Wallet, "balance")


def test_held_for_payment_follows_hold_and_release(
    session, wallet, audit, payment
):
    assert get_held_for_payment(session, wallet.id, payment.id) == D("0.00")

    hold(session, wallet, audit, payment, "102.50")

    assert get_held_for_payment(session, wallet.id, payment.id) == D("102.50")

    for bucket, amount in (
        ("Available", "102.50"),
        ("Held", "-102.50"),
    ):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="Release",
            bucket=bucket,
            amount=D(amount),
            wallet_id=wallet.id,
            payment_id=payment.id,
        )

    assert get_held_for_payment(session, wallet.id, payment.id) == D("0.00")
    assert entry_types_for_payment(session, wallet.id, payment.id) == {
        "Hold",
        "Release",
    }


def test_held_for_payment_returns_zero_after_full_charge(
    session, wallet, audit, payment
):
    hold(session, wallet, audit, payment, "102.50")

    assert get_held_for_payment(session, wallet.id, payment.id) == D("102.50")

    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Charge",
        bucket="Held",
        amount=D("-102.50"),
        wallet_id=wallet.id,
        payment_id=payment.id,
    )

    assert get_held_for_payment(session, wallet.id, payment.id) == D("0.00")


# ---- validation ---------------------------------------------------------------------


@pytest.mark.parametrize("amount", [100.0, 100, "100.00", None])
def test_amount_must_be_a_decimal(session, wallet, audit, amount):
    with pytest.raises(InvalidLedgerEntry, match="Decimal"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="TopUp",
            bucket="Available",
            amount=amount,
            wallet_id=wallet.id,
            top_up_method="SimulatedCard",
        )

    assert count(session) == 0


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-Infinity"])
def test_amount_must_be_finite(session, wallet, audit, amount):
    with pytest.raises(InvalidLedgerEntry, match="finite"):
        top_up(session, wallet, audit, D(amount))


def test_zero_amount_is_rejected(session, wallet, audit):
    with pytest.raises(InvalidLedgerEntry, match="zero"):
        top_up(session, wallet, audit, "0.00")


@pytest.mark.parametrize("amount", ["1.001", "10.505", "0.0001"])
def test_more_than_two_decimal_places_is_rejected(
    session, wallet, audit, amount
):
    with pytest.raises(InvalidLedgerEntry, match="2 decimal places"):
        top_up(session, wallet, audit, amount)


def test_tiny_amount_that_cannot_be_quantized_is_rejected_cleanly(
    session, wallet, audit
):
    with pytest.raises(InvalidLedgerEntry, match="money amount"):
        top_up(session, wallet, audit, D("1e-1000000"))


def test_trailing_zeros_beyond_two_places_are_still_the_same_amount(
    session, wallet, audit
):
    assert top_up(session, wallet, audit, "10.500").amount == D("10.50")


def test_amount_range_matches_numeric_12_2(session, wallet, audit):
    assert top_up(session, wallet, audit, "9999999999.99").id is not None

    with pytest.raises(InvalidLedgerEntry, match="too large"):
        top_up(session, wallet, audit, "10000000000.00")


def test_entry_needs_exactly_one_account(
    session, wallet, system_account, audit
):
    base = {
        "audit_record_id": audit.id,
        "entry_type": "Commission",
        "bucket": "Available",
        "amount": D("1.00"),
    }

    with pytest.raises(InvalidLedgerEntry, match="exactly one"):
        create_entry(session, **base)

    with pytest.raises(InvalidLedgerEntry, match="exactly one"):
        create_entry(
            session,
            wallet_id=wallet.id,
            system_account_id=system_account.id,
            **base,
        )


def test_unknown_type_and_bucket_are_rejected(session, wallet, audit):
    with pytest.raises(InvalidLedgerEntry, match="entry_type"):
        top_up(session, wallet, audit, entry_type="Gift")

    with pytest.raises(InvalidLedgerEntry, match="bucket"):
        top_up(session, wallet, audit, bucket="Frozen")


def test_system_account_entries_must_be_available(
    session, system_account, audit
):
    with pytest.raises(InvalidLedgerEntry, match="Available bucket"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="Commission",
            bucket="Held",
            amount=D("1.00"),
            system_account_id=system_account.id,
        )


def test_fee_income_belongs_to_a_system_account(session, wallet, audit):
    with pytest.raises(InvalidLedgerEntry, match="system account"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="FeeIncome",
            bucket="Available",
            amount=D("2.50"),
            wallet_id=wallet.id,
        )


@pytest.mark.parametrize(
    ("entry_type", "bucket", "amount"),
    [
        ("TopUp", "Available", "-10.00"),
        ("RefundCredit", "Available", "-10.00"),
        ("Hold", "Available", "10.00"),
        ("Hold", "Held", "-10.00"),
        ("Release", "Available", "-10.00"),
        ("Release", "Held", "10.00"),
        ("Charge", "Held", "10.00"),
        ("FeeIncome", "Available", "-2.50"),
    ],
)
def test_wrong_sign_is_rejected(
    session, wallet, system_account, audit, entry_type, bucket, amount
):
    account = (
        {"system_account_id": system_account.id}
        if entry_type == "FeeIncome"
        else {"wallet_id": wallet.id}
    )

    extra = {"top_up_method": "SimulatedCard"} if entry_type == "TopUp" else {}

    with pytest.raises(InvalidLedgerEntry, match="must be"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type=entry_type,
            bucket=bucket,
            amount=D(amount),
            **account,
            **extra,
        )


@pytest.mark.parametrize(
    ("entry_type", "bucket"),
    [
        ("TopUp", "Held"),
        ("Charge", "Available"),
        ("RefundCredit", "Held"),
    ],
)
def test_type_in_the_wrong_bucket_is_rejected(
    session, wallet, audit, entry_type, bucket
):
    with pytest.raises(InvalidLedgerEntry, match="not allowed in the"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type=entry_type,
            bucket=bucket,
            amount=D("10.00"),
            wallet_id=wallet.id,
            top_up_method="SimulatedCard" if entry_type == "TopUp" else None,
        )


def test_charge_and_refund_credit_are_valid(session, wallet, audit, payment):
    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Charge",
        bucket="Held",
        amount=D("-102.50"),
        wallet_id=wallet.id,
        payment_id=payment.id,
    )

    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="RefundCredit",
        bucket="Available",
        amount=D("100.00"),
        wallet_id=wallet.id,
        payment_id=payment.id,
    )

    assert count(session) == 2


def test_topup_method_rules(session, wallet, agent, audit):
    with pytest.raises(InvalidLedgerEntry, match="top_up_method"):
        top_up(session, wallet, audit, top_up_method="Bitcoin")

    with pytest.raises(InvalidLedgerEntry, match="required for TopUp"):
        top_up(session, wallet, audit, top_up_method=None)

    with pytest.raises(
        InvalidLedgerEntry,
        match="required for TopUp and only then",
    ):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="RefundCredit",
            bucket="Available",
            amount=D("1.00"),
            wallet_id=wallet.id,
            top_up_method="SimulatedCard",
        )


def test_agent_rules(session, wallet, agent, audit):
    with pytest.raises(InvalidLedgerEntry, match="agent_id"):
        top_up(session, wallet, audit, top_up_method="AgentCash")

    with pytest.raises(InvalidLedgerEntry, match="agent_id"):
        top_up(session, wallet, audit, agent_id=agent.id)


# ---- clean_idempotency_key -----------------------------------------------------------


@pytest.mark.parametrize(
    "key",
    [
        None,
        123,
        100.5,
        "",
        "   ",
        "x" * 101,
    ],
)
def test_clean_idempotency_key_rejects_invalid_values(key):
    with pytest.raises(InvalidLedgerEntry, match="idempotency_key"):
        clean_idempotency_key(key)


def test_clean_idempotency_key_trims_whitespace():
    assert clean_idempotency_key("  request-123  ") == "request-123"


def test_clean_idempotency_key_accepts_maximum_length():
    key = "k" * 100
    assert clean_idempotency_key(key) == key


# ---- idempotency keys -------------------------------------------------------------------


@pytest.mark.parametrize("key", ["", "   ", 123])
def test_blank_or_non_text_key_is_rejected(session, wallet, audit, key):
    with pytest.raises(InvalidLedgerEntry, match="idempotency_key"):
        top_up(session, wallet, audit, idempotency_key=key)


def test_key_length_limit(session, wallet, audit):
    assert top_up(
        session,
        wallet,
        audit,
        idempotency_key="k" * 100,
    ).id is not None

    with pytest.raises(InvalidLedgerEntry, match="at most 100"):
        top_up(session, wallet, audit, idempotency_key="k" * 101)


def test_only_topup_entries_may_carry_a_key(session, wallet, audit):
    with pytest.raises(InvalidLedgerEntry, match="only TopUp"):
        create_entry(
            session,
            audit_record_id=audit.id,
            entry_type="RefundCredit",
            bucket="Available",
            amount=D("1.00"),
            wallet_id=wallet.id,
            idempotency_key="abc",
        )


def test_same_key_on_the_same_wallet_is_refused_without_a_second_entry(
    session, wallet, audit
):
    first = top_up(
        session,
        wallet,
        audit,
        "100.00",
        idempotency_key="req-1",
    )

    with pytest.raises(DuplicateIdempotencyKey):
        top_up(
            session,
            wallet,
            audit,
            "100.00",
            idempotency_key="req-1",
        )

    assert count(session) == 1
    assert get_balances(session, wallet.id).available == D("100.00")
    assert find_entry_by_key(session, wallet.id, "req-1") is first


def test_the_session_is_usable_after_a_duplicate_key(session, wallet, audit):
    top_up(session, wallet, audit, "100.00", idempotency_key="req-1")

    with pytest.raises(DuplicateIdempotencyKey):
        top_up(session, wallet, audit, "100.00", idempotency_key="req-1")

    top_up(session, wallet, audit, "1.00", idempotency_key="req-2")
    assert count(session) == 2


def test_the_same_key_on_another_wallet_is_a_different_request(
    session, wallet, other_wallet, audit
):
    top_up(session, wallet, audit, "10.00", idempotency_key="req-1")
    top_up(session, other_wallet, audit, "10.00", idempotency_key="req-1")
    assert count(session) == 2


def test_entries_without_a_key_never_collide(session, wallet, audit):
    top_up(session, wallet, audit, "10.00")
    top_up(session, wallet, audit, "10.00")
    assert count(session) == 2


def test_key_is_trimmed_for_storing_and_lookup(session, wallet, audit):
    entry = top_up(
        session,
        wallet,
        audit,
        idempotency_key="  req-9  ",
    )

    assert entry.idempotency_key == "req-9"
    assert find_entry_by_key(session, wallet.id, " req-9 ") is entry

    with pytest.raises(DuplicateIdempotencyKey):
        top_up(session, wallet, audit, idempotency_key="req-9")


def test_find_entry_by_key_returns_none_when_unknown(
    session, wallet, other_wallet, audit
):
    top_up(session, wallet, audit, idempotency_key="req-1")

    assert find_entry_by_key(session, wallet.id, "nope") is None
    assert find_entry_by_key(session, other_wallet.id, "req-1") is None


@pytest.mark.parametrize(
    "key",
    [
        None,
        "",
        "   ",
        123,
        "k" * 101,
    ],
)
def test_find_entry_by_key_rejects_invalid_keys(session, wallet, key):
    with pytest.raises(InvalidLedgerEntry, match="idempotency_key"):
        find_entry_by_key(session, wallet.id, key)


# ---- database refusals ---------------------------------------------------------------


def test_unknown_audit_record_is_refused_and_leaves_no_row(session, wallet):
    with pytest.raises(LedgerEntryError):
        create_entry(
            session,
            audit_record_id=999_999_999,
            entry_type="TopUp",
            bucket="Available",
            amount=D("10.00"),
            wallet_id=wallet.id,
            top_up_method="SimulatedCard",
        )

    assert count(session) == 0


def test_session_stays_usable_after_a_refused_entry(session, wallet, audit):
    top_up(session, wallet, audit, "10.00")

    with pytest.raises(LedgerEntryError):
        create_entry(
            session,
            audit_record_id=999_999_999,
            entry_type="TopUp",
            bucket="Available",
            amount=D("10.00"),
            wallet_id=wallet.id,
            top_up_method="SimulatedCard",
        )

    top_up(session, wallet, audit, "5.00")
    assert get_balances(session, wallet.id).available == D("15.00")


# ---- caller transaction ownership and multi-row atomicity ----------------------------


def test_failed_second_hold_leg_can_be_rolled_back_by_caller(
    session, wallet, audit, payment
):
    # The first leg succeeds inside its own SAVEPOINT.
    create_entry(
        session,
        audit_record_id=audit.id,
        entry_type="Hold",
        bucket="Available",
        amount=D("-102.50"),
        wallet_id=wallet.id,
        payment_id=payment.id,
    )

    # The second leg fails because its audit record does not exist.
    with pytest.raises(LedgerEntryError):
        create_entry(
            session,
            audit_record_id=999_999_999,
            entry_type="Hold",
            bucket="Held",
            amount=D("102.50"),
            wallet_id=wallet.id,
            payment_id=payment.id,
        )

    # The first leg is still in the caller's transaction until caller rollback.
    assert count(session) == 1

    session.rollback()

    # The caller's rollback removes the successful first leg too.
    assert count(session) == 0
    assert get_held_for_payment(session, wallet.id, payment.id) == D("0.00")


def test_service_never_commits_or_rolls_back_caller_transaction(
    session, wallet, audit, monkeypatch
):
    def forbidden_commit():
        raise AssertionError("ledger_service must not call session.commit()")

    def forbidden_rollback():
        raise AssertionError("ledger_service must not call session.rollback()")

    monkeypatch.setattr(session, "commit", forbidden_commit)
    monkeypatch.setattr(session, "rollback", forbidden_rollback)

    try:
        # Successful insert.
        top_up(session, wallet, audit, "10.00")

        # Database failure must also leave transaction ownership to the caller.
        with pytest.raises(LedgerEntryError):
            create_entry(
                session,
                audit_record_id=999_999_999,
                entry_type="TopUp",
                bucket="Available",
                amount=D("5.00"),
                wallet_id=wallet.id,
                top_up_method="SimulatedCard",
            )

        assert session.in_transaction()

    finally:
        # Restore Session methods before the test/caller performs rollback.
        monkeypatch.undo()

    session.rollback()
    assert count(session) == 0


# ---- append-only ----------------------------------------------------------------------------


def test_there_is_no_update_or_delete_function():
    from app.modules.accounts_wallet.services import ledger_service

    public = [name for name in dir(ledger_service) if not name.startswith("_")]
    assert not [
        name
        for name in public
        if name.startswith(("update", "delete", "remove"))
    ]


def test_updating_an_entry_is_blocked(session, wallet, audit):
    entry = top_up(session, wallet, audit, "100.00")
    entry.amount = D("999.00")

    with pytest.raises(LedgerAppendOnlyError, match="no updates"):
        session.flush()

    session.rollback()


def test_deleting_an_entry_is_blocked(session, wallet, audit):
    entry = top_up(session, wallet, audit, "100.00")
    session.delete(entry)

    with pytest.raises(LedgerAppendOnlyError, match="no deletes"):
        session.flush()

    session.rollback()


def test_service_does_not_commit(session, wallet, audit):
    top_up(session, wallet, audit, "10.00")

    assert session.in_transaction()

    session.rollback()  # The caller owns the transaction.
    assert count(session) == 0
