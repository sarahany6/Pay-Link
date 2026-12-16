"""Fixtures for the payment API route tests (stage 1).

They build on payment_processing/tests/conftest.py (the rolled-back `session`,
`basic_level`, `customer`, `other_customer`, `agent`) and reuse the fake
biller and setup helpers of the pay-flow tests (pay_flow/support.py).

make_client(user) builds a new app holding only the payments router, so two
clients in one test can be two different users. Every outside piece is
replaced with a FastAPI dependency override:

  get_db, get_current_user   the test session and the chosen user (no user:
                             the real authentication runs, so no token -> 401)
  get_session_factory        sessions on the test connection (savepoints)
  get_adapter_factory        returns the FakeBiller
  get_fraud_check            a spy that records every request
  get_on_outcome             a spy that records every outcome
  get_today                  a fixed date
"""

from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.modules.accounts_wallet.models import SystemAccount
from app.modules.payment_processing.routes.dependencies import (
    get_adapter_factory,
    get_fraud_check,
    get_on_outcome,
    get_session_factory,
    get_today,
)
from app.modules.payment_processing.routes.payment_routes import router
from app.modules.payment_processing.tests.pay_flow.support import (
    START_BALANCE,
    FakeBiller,
    add_service,
    add_wallet,
)
from app.modules.payment_processing.tests.routes.support import (
    TODAY,
    SpyFraudCheck,
    add_user,
)
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db


@pytest.fixture
def session_factory(session):
    return sessionmaker(
        bind=session.bind,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )


@pytest.fixture
def fake_biller(session_factory):
    return FakeBiller(factory=session_factory)


@pytest.fixture
def get_fake_adapter(fake_biller):
    return lambda integration_key: fake_biller


@pytest.fixture
def fraud():
    return SpyFraudCheck()


@pytest.fixture
def outcomes():
    """Every PaymentOutcome given to on_outcome, in order."""
    return []


@pytest.fixture
def fee_income(session):
    account = SystemAccount(name="Fee Income")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def commission_payer(session):
    account = SystemAccount(name="Commission Payer")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def wallet(session, customer, fee_income):
    """The customer's wallet with START_BALANCE (500.00) available."""
    return add_wallet(session, customer, START_BALANCE)


@pytest.fixture
def agent_wallet(session, agent, commission_payer):
    return add_wallet(session, agent, Decimal("0.00"))


@pytest.fixture
def meter_service(session):
    """ElectroCo-like: required field meter_number, 5.00 to 10,000.00, fee 2.50."""
    return add_service(session)


@pytest.fixture
def other_agent(session):
    return add_user(session, "Agent")


@pytest.fixture
def admin(session):
    return add_user(session, "Admin")


@pytest.fixture
def support_employee(session):
    return add_user(session, "SupportEmployee")


@pytest.fixture
def make_client(session, session_factory, get_fake_adapter, fraud, outcomes):
    def _make(current_user=None):
        # Fixture rows become part of the outer test transaction, so a rollback
        # made by a route cannot remove them.
        session.commit()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides.update(
            {
                get_db: lambda: session,
                get_session_factory: lambda: session_factory,
                get_adapter_factory: lambda: get_fake_adapter,
                get_fraud_check: lambda: fraud,
                get_on_outcome: lambda: outcomes.append,
                get_today: lambda: TODAY,
            }
        )
        if current_user is not None:
            app.dependency_overrides[get_current_user] = lambda: current_user
        return TestClient(app)

    return _make
