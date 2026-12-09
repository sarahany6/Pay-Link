"""Database fixtures for the Accounts and Wallet tests.

Tests run against a separate PostgreSQL database named by TEST_DATABASE_URL.
The database name must end in "_test" and must differ from DATABASE_URL, so
the development database can never be touched. Every test runs inside a
transaction that is rolled back at the end.
"""

import os
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.shared.auth.password import hash_password

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Importing every module registers all 19 tables on Base.metadata, so the
# foreign keys to payments, fraud_rules, ... resolve when tables are created.
import app.modules.accounts_wallet
import app.modules.biller_catalog
import app.modules.fees_commissions
import app.modules.fraud_checks
import app.modules.notifications
import app.modules.payment_processing
import app.modules.reconciliation  # noqa: F401
from app.modules.accounts_wallet import (
    SystemAccount,
    User,
    VerificationLevel,
    Wallet,
)
from app.modules.accounts_wallet.services import record_audit
from app.modules.biller_catalog import Biller, BillerService
from app.modules.fees_commissions import FeeRule
from app.modules.payment_processing import Payment
from app.shared.database import Base


@pytest.fixture(scope="session")
def engine():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is not set")
    database = make_url(url).database or ""
    if not database.endswith("_test"):
        pytest.exit(f"refusing to run: database '{database}' does not end in _test")
    if url == os.getenv("DATABASE_URL"):
        pytest.exit("refusing to run: TEST_DATABASE_URL equals DATABASE_URL")
    engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def session(engine):
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def basic_level(session):
    level = VerificationLevel(name="Basic", daily_limit=Decimal("5000.00"))
    session.add(level)
    session.flush()
    return level


@pytest.fixture
def customer(session, basic_level):
    user = User(
        role="Customer",
        full_name="Test Customer",
        phone_number="01000000001",
        email="customer@example.com",
        password_hash=hash_password("TestPassword123!"),
        verification_level_id=basic_level.id,
    )
    session.add(user)
    session.flush()
    return user


@pytest.fixture
def wallet(session, customer):
    wallet = Wallet(user_id=customer.id)
    session.add(wallet)
    session.flush()
    return wallet


@pytest.fixture
def other_wallet(session, basic_level):
    user = User(
        role="Customer",
        full_name="Other Customer",
        phone_number="01000000002",
        email="other@example.com",
        password_hash=hash_password("TestPassword123!"),
        verification_level_id=basic_level.id,
    )
    session.add(user)
    session.flush()
    wallet = Wallet(user_id=user.id)
    session.add(wallet)
    session.flush()
    return wallet


@pytest.fixture
def agent(session):
    user = User(
        role="Agent",
        full_name="Test Agent",
        phone_number="01000000003",
        email="agent@example.com",
        password_hash=hash_password("TestPassword123!"),
        shop_name="Test Shop",
        terminal_id="TERM-0001",
    )
    session.add(user)
    session.flush()
    return user


@pytest.fixture
def system_account(session):
    account = SystemAccount(name="Fee Income")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def audit(session):
    return record_audit(session, action="Test", who="system:test", why="fixture")


def make_payment(session, customer_id, number=1):
    """Create a payment (and the biller/fee rule/service it needs if missing)."""
    service = session.scalars(select(BillerService)).first()
    if service is None:
        fee_rule = FeeRule(
            name="Test fixed fee", fee_type="Fixed", fixed_amount=Decimal("2.50")
        )
        biller = Biller(name="TestBiller", integration_key="testbiller")
        session.add_all([fee_rule, biller])
        session.flush()
        service = BillerService(
            biller_id=biller.id,
            fee_rule_id=fee_rule.id,
            name="Test service",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            required_fields=[],
        )
        session.add(service)
        session.flush()
    payment = Payment(
        reference=f"PAY-TEST-{number:04d}",
        idempotency_key=f"test-key-{number}",
        customer_id=customer_id,
        biller_service_id=service.id,
        bill_amount=Decimal("100.00"),
        fee=Decimal("2.50"),
        state="Initiated",
        created_at=datetime.now(UTC),
    )
    session.add(payment)
    session.flush()
    return payment


@pytest.fixture
def payment(session, customer):
    return make_payment(session, customer.id, 1)


@pytest.fixture
def payment2(session, customer):
    return make_payment(session, customer.id, 2)


@pytest.fixture
def make_payment_fn():
    return make_payment
