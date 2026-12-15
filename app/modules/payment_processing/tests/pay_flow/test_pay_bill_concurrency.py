"""pay_bill with real committed data and separate connections (stage 2).

Stage 1 ran every session on one rolled-back connection, so it could not show
that transaction 1 really commits before the biller call, or how two requests
at the same moment behave. Here each request runs on its own pooled
connection with real commits, like the app. The `committed` fixture (from
payment_processing/tests/conftest.py) empties every table before and after
each test.

  - hard case 4: two payments of 352.50 against 400.00 at the same moment;
    one Completed, one Rejected, the balance never below zero (NFR-01 counts).
  - hard case 1 as a race: the same key from two requests at the same moment.
  - durability: while the biller works, another connection already sees the
    payment SentToBiller with the money held, and neither the payment row nor
    the wallet row is locked, and no connection of the flow is left inside a
    transaction.
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.modules.accounts_wallet.models import LedgerEntry, SystemAccount, Wallet
from app.modules.accounts_wallet.services import get_wallet_balances, top_up
from app.modules.payment_processing import BillInquiry, Payment, pay_bill
from app.modules.payment_processing.tests.pay_flow.support import FakeBiller

D = Decimal
BALANCE = D("400.00")  # covers one payment of 352.50, not two
BILL = D("350.00")
FEE = D("2.50")
TOTAL = D("352.50")
ACCOUNT = "A-1001"
WAIT = 10  # seconds a barrier waits before the test fails instead of hanging

PAYMENT_UNLOCKED = text(
    "SELECT id FROM payments WHERE reference = :reference FOR UPDATE SKIP LOCKED"
)
WALLET_UNLOCKED = text("SELECT id FROM wallets WHERE id = :wallet_id FOR UPDATE SKIP LOCKED")
# other connections of this database that are inside an open transaction
IN_TRANSACTION = text(
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
    "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'"
)


@dataclass
class ProbingBiller(FakeBiller):
    """FakeBiller that also looks at locks and open transactions during pay()."""

    wallet_id: int = 0
    probes: list = field(default_factory=list)  # one dict per pay()

    def pay(self, payment_reference, account_number, amount):
        with self.factory() as s:
            probe = {
                "payment_unlocked": len(
                    s.execute(PAYMENT_UNLOCKED, {"reference": payment_reference}).all()
                ) == 1,
                "wallet_unlocked": len(
                    s.execute(WALLET_UNLOCKED, {"wallet_id": self.wallet_id}).all()
                ) == 1,
                "others_in_transaction": s.scalar(IN_TRANSACTION),
            }
            s.rollback()  # let go of the probe's own locks before going on
        self.probes.append(probe)
        return super().pay(payment_reference, account_number, amount)


@dataclass(frozen=True)
class Allowed:
    """A fraud verdict that lets the payment through (the shape of FraudDecision)."""

    rejected: bool = False
    reason: str | None = None


# ---- fixtures and helpers -----------------------------------------------------------------
@pytest.fixture
def factory(engine):
    return sessionmaker(engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def funded(engine, committed):
    """The `committed` customer and service, plus a wallet with BALANCE and the
    Fee Income account, all committed for real. Returns the ids."""
    with Session(engine, autoflush=False) as s:
        s.add(SystemAccount(name="Fee Income"))
        wallet = Wallet(user_id=committed["customer_id"])
        s.add(wallet)
        s.flush()
        top_up(
            s,
            wallet_id=wallet.id,
            amount=BALANCE,
            method="SimulatedCard",
            idempotency_key="setup-top-up",
            who="system:test",
            why="test setup",
        )
        s.commit()
        return {**committed, "wallet_id": wallet.id}


@pytest.fixture
def biller(factory, funded):
    return ProbingBiller(factory=factory, wallet_id=funded["wallet_id"])


def inquiry(ids):
    """Built directly: the `committed` service has no required fields to inquire with."""
    return BillInquiry(
        biller_service_id=ids["biller_service_id"],
        customer_inputs={"account_number": ACCOUNT},
        account_number=ACCOUNT,
        bill_amount=BILL,
        fee=FEE,
        total=TOTAL,
    )


def pay(factory, ids, biller, key, **extra):
    return pay_bill(
        factory,
        inquiry=inquiry(ids),
        customer_id=ids["customer_id"],
        idempotency_key=key,
        get_adapter=lambda integration_key: biller,
        **extra,
    )


def run_together(jobs):
    """Run every job in its own thread; return their results in job order."""
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = [pool.submit(job) for job in jobs]
        return [future.result(timeout=60) for future in futures]


def count(engine, model, *conditions):
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(model).where(*conditions))


def lowest_available_balance(engine, wallet_id):
    """The lowest Available balance the wallet ever had: the smallest running
    total of its Available ledger rows, in the order they were written."""
    with Session(engine) as s:
        amounts = s.scalars(
            select(LedgerEntry.amount)
            .where(LedgerEntry.wallet_id == wallet_id, LedgerEntry.bucket == "Available")
            .order_by(LedgerEntry.id)
        ).all()
    running, lowest = D("0.00"), D("0.00")
    for amount in amounts:
        running += amount
        lowest = min(lowest, running)
    return lowest


# ---- hard case 4: two payments, the balance covers one ------------------------------------
def test_two_payments_at_the_same_moment_one_completes_one_is_rejected(
    engine, factory, funded, biller
):
    # Both requests wait here, after their payment exists and just before the
    # hold, so they really race for the same wallet.
    at_the_hold = threading.Barrier(2, timeout=WAIT)

    def fraud_check(session, request):
        at_the_hold.wait()
        return Allowed()

    jobs = [
        lambda key=key: pay(factory, funded, biller, key, fraud_check=fraud_check)
        for key in ("key-a", "key-b")
    ]

    results = run_together(jobs)

    states = sorted(outcome.state for outcome, _created in results)
    assert states == ["Completed", "Rejected"]
    rejected = next(o for o, _ in results if o.state == "Rejected")
    completed = next(o for o, _ in results if o.state == "Completed")
    assert rejected.status_reason == "insufficient funds"
    # NFR-01 counts: one successful payment with one charge, one rejected with none
    assert count(engine, LedgerEntry, LedgerEntry.payment_id == completed.payment_id,
                 LedgerEntry.entry_type == "Charge") == 1
    assert count(engine, LedgerEntry, LedgerEntry.payment_id == rejected.payment_id) == 0
    assert len(biller.payments) == 1  # the rejected payment never reached the biller
    with Session(engine) as s:
        money = get_wallet_balances(s, funded["wallet_id"])
    assert (money.available, money.held) == (BALANCE - TOTAL, D("0.00"))
    assert lowest_available_balance(engine, funded["wallet_id"]) >= D("0.00")


# ---- hard case 1 as a race: the same key at the same moment ---------------------------------
@pytest.mark.parametrize("contenders", [2, 4])
def test_same_key_at_the_same_moment_gives_one_payment_one_hold_one_biller_call(
    engine, factory, funded, biller, contenders
):
    start = threading.Barrier(contenders, timeout=WAIT)
    notified = []

    def job():
        start.wait()
        return pay(factory, funded, biller, "same-key", on_outcome=notified.append)

    results = run_together([job] * contenders)

    assert sorted(created for _outcome, created in results) == (
        [False] * (contenders - 1) + [True]
    )
    assert len({outcome.reference for outcome, _created in results}) == 1
    assert count(engine, Payment) == 1
    payment_id = results[0][0].payment_id
    assert count(engine, LedgerEntry, LedgerEntry.payment_id == payment_id,
                 LedgerEntry.entry_type == "Hold") == 2  # one hold: Available and Held
    assert count(engine, LedgerEntry, LedgerEntry.payment_id == payment_id,
                 LedgerEntry.entry_type == "Charge") == 1
    assert len(biller.payments) == 1
    assert len(notified) == 1
    assert lowest_available_balance(engine, funded["wallet_id"]) >= D("0.00")


# ---- durability: committed before the biller call, nothing held open during it --------------
def test_payment_is_committed_and_nothing_is_locked_during_the_biller_call(
    factory, funded, biller
):
    outcome, _ = pay(factory, funded, biller, "key-1")

    assert outcome.state == "Completed"
    # seen from another connection while the biller was working
    assert biller.seen_during_pay == [("SentToBiller", TOTAL)]
    assert biller.probes == [
        {"payment_unlocked": True, "wallet_unlocked": True, "others_in_transaction": 0}
    ]


def test_unknown_payment_is_committed_with_the_money_held(engine, factory, funded, biller):
    biller.mode = "timeout"

    outcome, _ = pay(factory, funded, biller, "key-1")

    with Session(engine) as s:  # a fresh connection: only committed data
        payment = s.get(Payment, outcome.payment_id)
        money = get_wallet_balances(s, funded["wallet_id"])
    assert payment.state == "Unknown"
    assert payment.next_requery_at is not None
    assert (money.available, money.held) == (BALANCE - TOTAL, TOTAL)
