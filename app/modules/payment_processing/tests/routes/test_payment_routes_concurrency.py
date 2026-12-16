"""The pay route with real committed data and separate connections.

Like pay_flow/test_pay_bill_concurrency.py, but through the HTTP API: every
request gets its own session from a real sessionmaker, exactly as get_db and
SessionLocal give it in the app. The `committed` fixture (from
payment_processing/tests/conftest.py) empties every table before and after
each test.

The current user is loaded with the request's own get_db session, like the
real get_current_user does. That query opens a transaction on that session,
which is why the second test can see whether the route ends it before the
biller call (question 4).

  - hard case 4: two payments of 352.50 against 400.00 at the same moment
    through the API: one 201 Completed, one 422 Rejected, the balance never
    below zero.
  - no connection of the request is left inside a transaction while the
    biller works.
"""

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.modules.accounts_wallet import User
from app.modules.accounts_wallet.models import LedgerEntry, SystemAccount, Wallet
from app.modules.accounts_wallet.services import get_wallet_balances, top_up
from app.modules.biller_catalog import BillerService
from app.modules.payment_processing.routes.dependencies import (
    get_adapter_factory,
    get_fraud_check,
    get_on_outcome,
    get_session_factory,
    get_today,
)
from app.modules.payment_processing.routes.payment_routes import router
from app.modules.payment_processing.tests.pay_flow.support import METER, FakeBiller
from app.modules.payment_processing.tests.routes.support import (
    ALLOWED,
    TODAY,
    TOTAL,
    D,
    SpyFraudCheck,
)
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

BALANCE = D("400.00")  # covers one payment of 352.50, not two
WAIT = 10  # seconds a barrier waits before the test fails instead of hanging

# other connections of this database that are inside an open transaction
IN_TRANSACTION = text(
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
    "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'"
)


@dataclass
class ProbingBiller(FakeBiller):
    """FakeBiller that counts the other connections left in a transaction during pay()."""

    in_transaction: list = field(default_factory=list)

    def pay(self, payment_reference, account_number, amount):
        with self.factory() as s:
            self.in_transaction.append(s.scalar(IN_TRANSACTION))
            s.rollback()
        return super().pay(payment_reference, account_number, amount)


# ---- fixtures and helpers -----------------------------------------------------------------
@pytest.fixture
def factory(engine):
    return sessionmaker(engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def funded(engine, committed):
    """The `committed` customer and service, the service given a meter_number
    field (the inquiry needs one), a wallet with BALANCE and the Fee Income
    account, all committed for real. Returns the ids."""
    with Session(engine, autoflush=False) as s:
        s.get(BillerService, committed["biller_service_id"]).required_fields = ["meter_number"]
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
def biller(factory):
    return ProbingBiller(factory=factory)


def make_app(factory, user_id, biller, fraud_check):
    """The payments router with real per-request sessions."""

    def db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    def current_user(session: Session = Depends(get_db)):
        return session.get(User, user_id)  # opens a transaction, like the real one

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides.update(
        {
            get_db: db,
            get_current_user: current_user,
            get_session_factory: lambda: factory,
            get_adapter_factory: lambda: (lambda integration_key: biller),
            get_fraud_check: lambda: fraud_check,
            get_on_outcome: lambda: (lambda outcome: None),
            get_today: lambda: TODAY,
        }
    )
    return app


def body(ids, key):
    return {
        "biller_service_id": ids["biller_service_id"],
        "customer_inputs": {"meter_number": METER},
        "idempotency_key": key,
        "expected_total": TOTAL,
    }


def run_together(jobs):
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = [pool.submit(job) for job in jobs]
        return [future.result(timeout=60) for future in futures]


def lowest_available_balance(engine, wallet_id):
    """The smallest running total of the wallet's Available ledger rows."""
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


# ---- hard case 4 through the API --------------------------------------------------------------
def test_two_payments_at_the_same_moment_one_201_completed_one_422_rejected(
    engine, factory, funded, biller
):
    # Both requests wait here, after their payment exists and just before the
    # hold, so they really race for the same wallet.
    at_the_hold = threading.Barrier(2, timeout=WAIT)

    def fraud_check(session, request):
        at_the_hold.wait()
        return ALLOWED

    app = make_app(factory, funded["customer_id"], biller, fraud_check)

    def job(key):
        return TestClient(app).post("/payments", json=body(funded, key))

    responses = run_together([lambda: job("key-a"), lambda: job("key-b")])

    by_status = sorted((r.status_code, r.json()["state"]) for r in responses)
    assert by_status == [(201, "Completed"), (422, "Rejected")]
    rejected = next(r.json() for r in responses if r.status_code == 422)
    assert rejected["status_reason"] == "insufficient funds"
    assert len(biller.payments) == 1  # the rejected one never reached the biller
    with Session(engine) as s:
        money = get_wallet_balances(s, funded["wallet_id"])
    assert (money.available, money.held) == (BALANCE - D(TOTAL), D("0.00"))
    assert lowest_available_balance(engine, funded["wallet_id"]) >= D("0.00")


# ---- question 4: nothing of the request is held open during the biller call ---------------
def test_no_connection_of_the_request_is_in_a_transaction_during_the_biller_call(
    factory, funded, biller
):
    app = make_app(factory, funded["customer_id"], biller, SpyFraudCheck())

    response = TestClient(app).post("/payments", json=body(funded, "key-1"))

    assert response.status_code == 201
    assert biller.in_transaction == [0]
