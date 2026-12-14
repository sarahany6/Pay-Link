"""Races and row locks, with real committed data and separate connections.

Each worker runs in its own session (its own connection, its own transaction)
and all workers start at the same moment (a barrier), the same way the wallet
concurrency tests do it. The `committed` fixture empties the tables around
every test.
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.modules.payment_processing import (
    Payment,
    PaymentStateChange,
    create_payment,
    transition,
)
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.state import InvalidTransition

PROBE_LOCK = text("SELECT id FROM payments WHERE id = :id FOR UPDATE SKIP LOCKED")


def run_parallel(engine, jobs):
    """Run each job in its own session at the same moment.

    Returns one ("ok", value) or ("error", exception) per job. Only
    InvalidTransition is an expected error; anything else is raised to the test.
    """
    barrier = threading.Barrier(len(jobs))

    def worker(job):
        with Session(engine, expire_on_commit=False, autoflush=False) as s:
            barrier.wait()
            try:
                value = job(s)
                s.commit()
                return ("ok", value)
            except InvalidTransition as exc:
                s.rollback()
                return ("error", exc)

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(worker, jobs))


def outcomes(results):
    return sorted(type(r).__name__ if kind == "error" else "ok" for kind, r in results)


def create_job(ids, key):
    def job(s):
        payment, created = create_payment(
            s,
            customer_id=ids["customer_id"],
            idempotency_key=key,
            biller_service_id=ids["biller_service_id"],
            bill_amount=Decimal("100.00"),
            fee=Decimal("2.50"),
            customer_inputs={},
        )
        return payment.id, created

    return job


def transition_job(payment_id, target):
    def job(s):
        return transition(s, payment_id, target, trigger_source="system:test").state

    return job


def committed_payment(engine, ids, state="Initiated"):
    """Create a payment for real. Returns (id, reference)."""
    with Session(engine, autoflush=False) as s:
        payment_id, _created = create_job(ids, "setup-key")(s)
        s.execute(update(Payment).where(Payment.id == payment_id).values(state=state))
        reference = s.scalar(select(Payment.reference).where(Payment.id == payment_id))
        s.commit()
    return payment_id, reference


def count(engine, model, *conditions):
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(model).where(*conditions))


# ---- same idempotency key, two sessions at the same moment ------------------------
@pytest.mark.parametrize("contenders", [2, 4])
def test_sessions_racing_the_same_key_give_one_row(engine, committed, contenders):
    jobs = [create_job(committed, "race-key") for _ in range(contenders)]

    results = run_parallel(engine, jobs)

    values = [value for _kind, value in results]
    assert sorted(created for _id, created in values) == (
        [False] * (contenders - 1) + [True]
    )
    assert len({payment_id for payment_id, _created in values}) == 1  # same payment
    assert count(engine, Payment) == 1
    assert count(engine, PaymentStateChange) == 1  # only the winner wrote history


# ---- same payment, two sessions moving it at the same moment -----------------------
@pytest.mark.parametrize("contenders", [2, 4])
def test_sessions_making_the_same_move_leave_exactly_one_history_row(
    engine, committed, contenders
):
    payment_id, _ = committed_payment(engine, committed)
    jobs = [transition_job(payment_id, "FundsHeld") for _ in range(contenders)]

    results = run_parallel(engine, jobs)

    assert outcomes(results) == ["InvalidTransition"] * (contenders - 1) + ["ok"]
    assert count(
        engine,
        PaymentStateChange,
        PaymentStateChange.payment_id == payment_id,
        PaymentStateChange.from_state == "Initiated",
        PaymentStateChange.to_state == "FundsHeld",
    ) == 1
    assert count(engine, PaymentStateChange) == 2  # creation row + that one move
    with Session(engine) as s:
        assert s.get(Payment, payment_id).state == "FundsHeld"


def test_sessions_making_competing_moves_let_only_one_win(engine, committed):
    """A callback says Completed while the re-query says Failed.

    Both are final-ish moves out of SentToBiller, so whichever gets the lock
    first wins and the other must be refused (Completed and Failed cannot be
    reached from each other).
    """
    payment_id, _ = committed_payment(engine, committed, state="SentToBiller")

    results = run_parallel(
        engine,
        [transition_job(payment_id, "Completed"), transition_job(payment_id, "Failed")],
    )

    assert outcomes(results) == ["InvalidTransition", "ok"]
    winner = next(value for kind, value in results if kind == "ok")
    with Session(engine) as s:
        assert s.get(Payment, payment_id).state == winner
    assert count(
        engine,
        PaymentStateChange,
        PaymentStateChange.payment_id == payment_id,
        PaymentStateChange.from_state == "SentToBiller",
    ) == 1  # exactly one move out of SentToBiller


# ---- the row lock itself --------------------------------------------------------------
def test_get_for_update_locks_the_row_until_the_transaction_ends(engine, committed):
    payment_id, _ = committed_payment(engine, committed)

    with Session(engine) as holder:
        PaymentRepository(holder).get_for_update(payment_id)
        with engine.connect() as probe:
            skipped = probe.execute(PROBE_LOCK, {"id": payment_id}).all()
        assert skipped == []  # another connection cannot lock it meanwhile

    with engine.connect() as probe:
        free = probe.execute(PROBE_LOCK, {"id": payment_id}).all()
    assert len(free) == 1  # released when the holder's transaction ended


def test_get_for_update_returns_fresh_data_not_a_stale_object(engine, committed):
    payment_id, reference = committed_payment(engine, committed)

    with Session(engine, autoflush=False) as first:
        repo = PaymentRepository(first)
        loaded = repo.get_by_reference(reference)
        assert loaded.state == "Initiated"  # now it sits in this session's memory
        with engine.begin() as other:
            other.execute(
                text("UPDATE payments SET state = 'FundsHeld' WHERE id = :id"),
                {"id": payment_id},
            )

        locked = repo.get_for_update(payment_id)

        assert locked is loaded
        assert locked.state == "FundsHeld"  # re-read from the database under the lock
