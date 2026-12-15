"""Two sessions firing an outcome for the same payment at the same moment.

Real committed rows and separate connections (the `committed` fixture empties
every table around each test). The helpers come from the existing race tests:
run_parallel starts every job at the same moment with a threading.Barrier and
a ThreadPoolExecutor, and accepts only InvalidTransition as an expected error.
"""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import LedgerEntry, SystemAccount, Wallet
from app.modules.accounts_wallet.services import (
    get_wallet_balances,
    hold_funds,
    top_up,
)
from app.modules.payment_processing import (
    Payment,
    PaymentStateChange,
    complete_payment,
    create_payment,
    fail_payment,
    transition,
)
from app.modules.payment_processing.tests.test_payment_concurrency import (
    count,
    outcomes,
    run_parallel,
)

D = Decimal
START_BALANCE = D("200.00")


def committed_held_payment(engine, ids, state="SentToBiller"):
    """A funded wallet and a payment holding 102.50 on it, committed for real.

    Returns (payment_id, wallet_id).
    """
    with Session(engine, autoflush=False) as s:
        wallet = Wallet(user_id=ids["customer_id"])
        s.add_all([wallet, SystemAccount(name="Fee Income")])
        s.flush()
        top_up(
            s,
            wallet_id=wallet.id,
            amount=START_BALANCE,
            method="SimulatedCard",
            idempotency_key="setup-top-up",
            who="system:test",
            why="test setup",
        )
        payment, _ = create_payment(
            s,
            customer_id=ids["customer_id"],
            idempotency_key="setup-key",
            biller_service_id=ids["biller_service_id"],
            bill_amount=D("100.00"),
            fee=D("2.50"),
            customer_inputs={},
        )
        transition(s, payment.id, "FundsHeld", trigger_source="system:test")
        hold_funds(
            s,
            wallet_id=wallet.id,
            payment_id=payment.id,
            amount=D("102.50"),
            who="system:test",
            why="test setup",
        )
        transition(s, payment.id, "SentToBiller", trigger_source="system:test")
        if state == "Unknown":
            transition(s, payment.id, "Unknown", trigger_source="system:test")
        s.commit()
        return payment.id, wallet.id


def complete_job(payment_id):
    def job(s):
        return complete_payment(s, payment_id, trigger_source="biller:test").payment.state

    return job


def fail_job(payment_id):
    def job(s):
        return fail_payment(
            s, payment_id, trigger_source="biller:test", reason="biller refused"
        ).state

    return job


def entries(engine, payment_id, entry_type):
    return count(
        engine,
        LedgerEntry,
        LedgerEntry.payment_id == payment_id,
        LedgerEntry.entry_type == entry_type,
    )


def wallet_balances(engine, wallet_id):
    with Session(engine) as s:
        result = get_wallet_balances(s, wallet_id)
        return result.available, result.held


def final_state(engine, payment_id):
    with Session(engine) as s:
        return s.get(Payment, payment_id).state


# ---- the same outcome twice at the same moment ---------------------------------------
@pytest.mark.parametrize("contenders", [2, 4])
def test_sessions_completing_at_the_same_moment_move_the_money_once(
    engine, committed, contenders
):
    payment_id, wallet_id = committed_held_payment(engine, committed)

    results = run_parallel(engine, [complete_job(payment_id)] * contenders)

    assert outcomes(results) == ["InvalidTransition"] * (contenders - 1) + ["ok"]
    assert final_state(engine, payment_id) == "Completed"
    assert entries(engine, payment_id, "Charge") == 1
    assert entries(engine, payment_id, "FeeIncome") == 1
    assert wallet_balances(engine, wallet_id) == (D("97.50"), D("0.00"))
    assert count(
        engine,
        PaymentStateChange,
        PaymentStateChange.payment_id == payment_id,
        PaymentStateChange.to_state == "Completed",
    ) == 1


@pytest.mark.parametrize("contenders", [2, 4])
def test_sessions_failing_at_the_same_moment_release_the_hold_once(
    engine, committed, contenders
):
    payment_id, wallet_id = committed_held_payment(engine, committed)

    results = run_parallel(engine, [fail_job(payment_id)] * contenders)

    assert outcomes(results) == ["InvalidTransition"] * (contenders - 1) + ["ok"]
    assert final_state(engine, payment_id) == "Refunded"
    assert entries(engine, payment_id, "Release") == 2  # one release = 2 rows
    assert wallet_balances(engine, wallet_id) == (START_BALANCE, D("0.00"))
    assert count(
        engine,
        PaymentStateChange,
        PaymentStateChange.payment_id == payment_id,
        PaymentStateChange.to_state.in_(["Failed", "Refunded"]),
    ) == 2


# ---- a success and a failure racing ----------------------------------------------------
def test_a_success_and_a_failure_at_the_same_moment_let_only_one_win(engine, committed):
    """The re-query says success while reconciliation says failed (Unknown)."""
    payment_id, wallet_id = committed_held_payment(engine, committed, state="Unknown")

    results = run_parallel(engine, [complete_job(payment_id), fail_job(payment_id)])

    assert outcomes(results) == ["InvalidTransition", "ok"]
    winner = next(value for kind, value in results if kind == "ok")
    assert final_state(engine, payment_id) == winner
    charges = entries(engine, payment_id, "Charge")
    releases = entries(engine, payment_id, "Release")
    if winner == "Completed":
        assert (charges, releases) == (1, 0)
        assert wallet_balances(engine, wallet_id) == (D("97.50"), D("0.00"))
    else:
        assert winner == "Refunded"
        assert (charges, releases) == (0, 2)
        assert wallet_balances(engine, wallet_id) == (START_BALANCE, D("0.00"))
    assert count(
        engine,
        PaymentStateChange,
        PaymentStateChange.payment_id == payment_id,
        PaymentStateChange.from_state == "Unknown",
    ) == 1  # exactly one move out of Unknown
