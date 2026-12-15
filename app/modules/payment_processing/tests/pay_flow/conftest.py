"""Fixtures for the pay-a-bill flow tests (stage 1).

They build on payment_processing/tests/conftest.py (the rolled-back `session`,
`customer`, `agent`). Everything stays on that one test connection.

session_factory: pay_bill needs a factory, not a session, because it commits
more than once (see the flow's docstring). The factory makes sessions on the
test connection with join_transaction_mode="create_savepoint", so each commit
only releases a savepoint and the whole test is still rolled back at the end.
The tests that need real, separate transactions come in stage 2.
"""

from decimal import Decimal

import pytest
from sqlalchemy.orm import sessionmaker

from app.modules.accounts_wallet.models import SystemAccount
from app.modules.payment_processing.tests.pay_flow.support import (
    START_BALANCE,
    FakeBiller,
    add_service,
    add_wallet,
)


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
def adapter_keys():
    """The integration keys the flow asked get_adapter for, in order."""
    return []


@pytest.fixture
def get_fake_adapter(fake_biller, adapter_keys):
    def get_adapter(integration_key):
        adapter_keys.append(integration_key)
        return fake_biller

    return get_adapter


@pytest.fixture
def outcomes():
    """Every PaymentOutcome passed to on_outcome, in order."""
    return []


@pytest.fixture
def record_outcome(outcomes):
    return outcomes.append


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
    """The customer's wallet with START_BALANCE available."""
    return add_wallet(session, customer, START_BALANCE)


@pytest.fixture
def agent_wallet(session, agent, commission_payer):
    return add_wallet(session, agent, Decimal("0.00"))


@pytest.fixture
def meter_service(session):
    """An ElectroCo-like service: meter_number, 5.00 to 10,000.00, fixed 2.50 fee."""
    return add_service(session)
