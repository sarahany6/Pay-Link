"""Top-ups: SimulatedCard and AgentCash, idempotency keys, concurrent repeats."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import (
    AuditRecord,
    LedgerEntry,
    User,
    VerificationLevel,
    Wallet,
)
from app.modules.accounts_wallet.services import get_balances, top_up
from app.modules.accounts_wallet.services.exceptions import (
    AccountBlocked,
    IdempotencyConflict,
    InvalidAgent,
    InvalidAmount,
    InvalidLedgerEntry,
    InvalidTopUp,
    WalletModuleError,
    WalletNotFound,
)
from app.shared.auth.password import hash_password
from app.shared.database import Base

D = Decimal


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def do_top_up(session, wallet, **kw):
    data = {
        "wallet_id": wallet.id,
        "amount": D("100.00"),
        "method": "SimulatedCard",
        "idempotency_key": "req-1",
        "who": "customer:1",
        "why": "top-up by card",
    }
    data.update(kw)
    return top_up(session, **data)


# ---- successful top-ups -----------------------------------------------------------
def test_simulated_card_top_up(session, wallet):
    result = do_top_up(session, wallet)
    entry = result.entry
    assert result.created is True
    assert entry.entry_type == "TopUp"
    assert entry.bucket == "Available"
    assert entry.amount == D("100.00")
    assert entry.wallet_id == wallet.id
    assert entry.top_up_method == "SimulatedCard"
    assert entry.agent_id is None
    assert entry.idempotency_key == "req-1"
    balances = get_balances(session, wallet.id)
    assert (balances.available, balances.held) == (D("100.00"), D("0.00"))


def test_agent_cash_top_up_records_the_agent(session, wallet, agent):
    result = do_top_up(
        session, wallet, method="AgentCash", agent_id=agent.id, who="agent:1"
    )
    assert result.created is True
    assert result.entry.top_up_method == "AgentCash"
    assert result.entry.agent_id == agent.id
    assert get_balances(session, wallet.id).available == D("100.00")


def test_top_up_writes_one_audit_record_linked_to_the_entry(session, wallet):
    before = count(session, AuditRecord)
    entry = do_top_up(session, wallet, why="card top-up").entry
    assert count(session, AuditRecord) == before + 1
    audit = session.get(AuditRecord, entry.audit_record_id)
    assert audit.action == "TopUp"
    assert audit.who == "customer:1"
    assert audit.why == "card top-up"
    assert audit.payment_id is None


def test_audit_can_record_the_acting_user(session, wallet, customer):
    entry = do_top_up(session, wallet, performed_by_user_id=customer.id).entry
    audit = session.get(AuditRecord, entry.audit_record_id)
    assert audit.performed_by_user_id == customer.id


def test_top_ups_with_different_keys_add_up(session, wallet):
    do_top_up(session, wallet, idempotency_key="a", amount=D("10.00"))
    do_top_up(session, wallet, idempotency_key="b", amount=D("10.00"))
    assert get_balances(session, wallet.id).available == D("20.00")


# ---- invalid input -------------------------------------------------------------------
@pytest.mark.parametrize("amount", [D("0.00"), D("-1.00"), D("1.001")])
def test_invalid_amounts_are_rejected(session, wallet, amount):
    with pytest.raises(InvalidAmount):
        do_top_up(session, wallet, amount=amount)
    assert count(session, LedgerEntry) == 0


@pytest.mark.parametrize("amount", [100.0, 100, "100.00", None])
def test_non_decimal_amounts_are_rejected(session, wallet, amount):
    with pytest.raises(InvalidAmount, match="Decimal"):
        do_top_up(session, wallet, amount=amount)


@pytest.mark.parametrize("method", ["Bitcoin", "", None, "simulatedcard"])
def test_invalid_method_is_rejected(session, wallet, method):
    with pytest.raises(InvalidTopUp, match="method"):
        do_top_up(session, wallet, method=method)
    assert count(session, LedgerEntry) == 0
    assert count(session, AuditRecord) == 0


def test_agent_cash_needs_an_agent(session, wallet):
    with pytest.raises(InvalidTopUp, match="agent_id is required"):
        do_top_up(session, wallet, method="AgentCash")


def test_simulated_card_must_not_have_an_agent(session, wallet, agent):
    with pytest.raises(InvalidTopUp, match="only allowed for AgentCash"):
        do_top_up(session, wallet, agent_id=agent.id)


def test_agent_must_exist_and_be_an_agent(session, wallet, other_wallet):
    customer_id = session.get(Wallet, other_wallet.id).user_id
    with pytest.raises(InvalidAgent, match="not an agent"):
        do_top_up(session, wallet, method="AgentCash", agent_id=customer_id)
    with pytest.raises(InvalidAgent):
        do_top_up(session, wallet, method="AgentCash", agent_id=999_999_999)


def test_blocked_agent_is_rejected(session, wallet, agent):
    agent.status = "Blocked"
    session.flush()
    with pytest.raises(InvalidAgent, match="not active"):
        do_top_up(session, wallet, method="AgentCash", agent_id=agent.id)
    assert count(session, LedgerEntry) == 0


@pytest.mark.parametrize("key", ["", "   ", None, 123, "k" * 101])
def test_the_idempotency_key_is_required_and_valid(session, wallet, key):
    with pytest.raises((InvalidLedgerEntry, InvalidTopUp)):
        do_top_up(session, wallet, idempotency_key=key)
    assert count(session, LedgerEntry) == 0


def test_missing_wallet_is_reported(session):
    with pytest.raises(WalletNotFound):
        top_up(
            session,
            wallet_id=999_999_999,
            amount=D("10.00"),
            method="SimulatedCard",
            idempotency_key="k",
            who="x",
            why="y",
        )


def test_blocked_owner_cannot_top_up(session, wallet, customer):
    customer.status = "Blocked"
    session.flush()
    with pytest.raises(AccountBlocked):
        do_top_up(session, wallet)
    assert count(session, LedgerEntry) == 0
    assert count(session, AuditRecord) == 0


# ---- idempotency ------------------------------------------------------------------------
def test_repeat_with_the_same_key_returns_the_original_result(session, wallet):
    first = do_top_up(session, wallet)
    second = do_top_up(session, wallet)
    assert first.created is True
    assert second.created is False
    assert second.entry.id == first.entry.id


def test_repeat_creates_no_second_ledger_entry_or_audit_record(session, wallet):
    do_top_up(session, wallet)
    rows, audits = count(session, LedgerEntry), count(session, AuditRecord)
    for _ in range(3):
        do_top_up(session, wallet)
    assert count(session, LedgerEntry) == rows == 1
    assert count(session, AuditRecord) == audits == 1


def test_repeat_does_not_change_the_balance(session, wallet):
    do_top_up(session, wallet)
    do_top_up(session, wallet)
    assert get_balances(session, wallet.id).available == D("100.00")


def test_repeat_of_an_agent_cash_top_up_returns_the_original(session, wallet, agent):
    kw = {"method": "AgentCash", "agent_id": agent.id}
    first = do_top_up(session, wallet, **kw)
    second = do_top_up(session, wallet, **kw)
    assert (first.created, second.created) == (True, False)
    assert second.entry.id == first.entry.id


def test_same_key_with_a_different_request_is_a_conflict(session, wallet, agent):
    do_top_up(session, wallet)
    with pytest.raises(IdempotencyConflict):
        do_top_up(session, wallet, amount=D("200.00"))
    with pytest.raises(IdempotencyConflict):
        do_top_up(session, wallet, method="AgentCash", agent_id=agent.id)
    assert count(session, LedgerEntry) == 1
    assert get_balances(session, wallet.id).available == D("100.00")


def test_the_same_key_on_another_wallet_is_a_separate_top_up(
    session, wallet, other_wallet
):
    do_top_up(session, wallet)
    result = do_top_up(session, other_wallet)
    assert result.created is True
    assert count(session, LedgerEntry) == 2


def test_the_key_is_trimmed(session, wallet):
    first = do_top_up(session, wallet, idempotency_key=" req-1 ")
    second = do_top_up(session, wallet, idempotency_key="req-1")
    assert second.created is False
    assert second.entry.id == first.entry.id


def test_a_repeat_is_still_answered_after_the_owner_was_blocked(
    session, wallet, customer
):
    first = do_top_up(session, wallet)
    customer.status = "Blocked"
    session.flush()
    again = do_top_up(session, wallet)
    assert again.created is False
    assert again.entry.id == first.entry.id


def test_session_is_usable_after_a_conflict(session, wallet):
    do_top_up(session, wallet)
    with pytest.raises(IdempotencyConflict):
        do_top_up(session, wallet, amount=D("5.00"))
    do_top_up(session, wallet, idempotency_key="req-2", amount=D("5.00"))
    assert get_balances(session, wallet.id).available == D("105.00")


def test_service_does_not_commit(session, wallet):
    do_top_up(session, wallet)
    assert session.in_transaction()
    session.rollback()
    assert count(session, LedgerEntry) == 0


# ---- concurrent repeats (real committed data, separate connections) -----------------------
def reset(engine):
    names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def committed_wallet(engine):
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
        s.add(wallet)
        s.commit()
        wallet_id = wallet.id
    yield wallet_id
    reset(engine)


def run_parallel(engine, jobs):
    import threading
    from concurrent.futures import ThreadPoolExecutor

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


def test_concurrent_requests_with_one_key_top_up_once(engine, committed_wallet):
    def job(s):
        return top_up(
            s,
            wallet_id=committed_wallet,
            amount=D("50.00"),
            method="SimulatedCard",
            idempotency_key="same-key",
            who="customer:1",
            why="double click",
        )

    results = run_parallel(engine, [job] * 5)
    assert all(kind == "ok" for kind, _ in results)
    flags = sorted(result.created for _, result in results)
    assert flags == [False] * 4 + [True]
    assert len({result.entry.id for _, result in results}) == 1
    with Session(engine) as s:
        assert count(s, LedgerEntry) == 1
        assert count(s, AuditRecord) == 1
        assert get_balances(s, committed_wallet).available == D("50.00")


def test_concurrent_requests_with_different_keys_all_apply(engine, committed_wallet):
    def job_for(key):
        return lambda s: top_up(
            s,
            wallet_id=committed_wallet,
            amount=D("10.00"),
            method="SimulatedCard",
            idempotency_key=key,
            who="customer:1",
            why="parallel",
        )

    results = run_parallel(engine, [job_for(f"k{i}") for i in range(4)])
    assert all(kind == "ok" and result.created for kind, result in results)
    with Session(engine) as s:
        assert get_balances(s, committed_wallet).available == D("40.00")
