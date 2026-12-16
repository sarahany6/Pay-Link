"""Fixtures for the re-query scheduler tests.

They build on payment_processing/tests/conftest.py (the rolled-back `session`,
`customer`, `biller_service` with integration key "testbiller"). Everything
stays on that one test connection, except the tests that use `committed`.

session_factory: run_due_requeries and the sweep run each job in its own
session and commit it. The factory makes sessions on the test connection with
join_transaction_mode="create_savepoint", so each commit only releases a
savepoint and the whole test is still rolled back at the end.
"""

import itertools

import pytest
from sqlalchemy.orm import sessionmaker

from app.modules.accounts_wallet.models import SystemAccount
from app.modules.payment_processing.tests.pay_flow.support import add_wallet
from app.modules.payment_processing.tests.requery.support import (
    START_BALANCE,
    StatusBiller,
    make_unknown,
    sent_payment,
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
def fee_income(session):
    account = SystemAccount(name="Fee Income")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def wallet(session, customer, fee_income):
    """The customer's wallet with START_BALANCE available."""
    return add_wallet(session, customer, START_BALANCE)


@pytest.fixture
def biller():
    return StatusBiller()


@pytest.fixture
def adapter_keys():
    """The integration keys the scheduler asked the adapter factory for, in order."""
    return []


@pytest.fixture
def adapter_factory(biller, adapter_keys):
    def get_adapter(integration_key):
        adapter_keys.append(integration_key)
        return biller

    return get_adapter


@pytest.fixture
def outcomes():
    """Every PaymentOutcome passed to on_outcome, in order."""
    return []


@pytest.fixture
def record_outcome(outcomes):
    return outcomes.append


@pytest.fixture
def new_sent(session, customer, biller_service, wallet):
    """Return a function that makes a held SentToBiller payment."""
    keys = itertools.count(1)

    def make(*, service=None):
        return sent_payment(
            session,
            customer_id=customer.id,
            biller_service_id=(service or biller_service).id,
            wallet_id=wallet.id,
            key=f"requery-key-{next(keys)}",
        )

    return make


@pytest.fixture
def new_unknown(session, new_sent):
    """Return a function that makes a held Unknown payment (see make_unknown)."""

    def make(*, service=None, **unknown):
        payment = new_sent(service=service)
        make_unknown(session, payment.id, **unknown)
        return payment

    return make
