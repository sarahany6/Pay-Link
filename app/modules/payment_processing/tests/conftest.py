"""Database fixtures for the Payment Processing tests.

Same approach as the Accounts and Wallet and the Support tests: a separate
PostgreSQL database named by TEST_DATABASE_URL (its name must end in "_test"
and must differ from DATABASE_URL, so the development database can never be
touched).

Two kinds of fixtures:
  - `session`: every test runs inside a transaction that is rolled back at the
    end. Used for everything that needs one connection.
  - `committed`: real committed rows and separate connections, for the tests
    that need two sessions at the same moment (races and row locks). It
    truncates every table before and after the test.

The session uses autoflush=False, exactly like SessionLocal in the app. That
way a service that forgets to flush fails here instead of only in production.
"""

import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Importing every module registers all tables on Base.metadata, so the foreign
# keys to users, biller_services, fraud_rules, ... resolve when tables are made.
import app.modules.accounts_wallet
import app.modules.biller_catalog
import app.modules.fees_commissions
import app.modules.fraud_checks
import app.modules.notifications
import app.modules.payment_processing
import app.modules.reconciliation  # noqa: F401
from app.modules.accounts_wallet import User, VerificationLevel
from app.modules.biller_catalog import Biller, BillerService
from app.modules.fees_commissions import FeeRule
from app.shared.database import Base

PASSWORD_HASH = "test-password-hash"


def add_customer(session, level, number):
    user = User(
        role="Customer",
        full_name=f"Test Customer {number}",
        phone_number=f"0100000000{number}",
        email=f"customer{number}@example.com",
        password_hash=PASSWORD_HASH,
        verification_level_id=level.id,
    )
    session.add(user)
    session.flush()
    return user


def add_agent(session):
    user = User(
        role="Agent",
        full_name="Test Agent",
        phone_number="01000000099",
        email="agent@example.com",
        password_hash=PASSWORD_HASH,
        shop_name="Test Shop",
        terminal_id="TERM-0001",
    )
    session.add(user)
    session.flush()
    return user


def add_level(session):
    level = VerificationLevel(name="Basic", daily_limit=Decimal("5000.00"))
    session.add(level)
    session.flush()
    return level


def add_biller_service(session):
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
    return service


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
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", autoflush=False
    )
    yield session
    session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def basic_level(session):
    return add_level(session)


@pytest.fixture
def customer(session, basic_level):
    return add_customer(session, basic_level, 1)


@pytest.fixture
def other_customer(session, basic_level):
    return add_customer(session, basic_level, 2)


@pytest.fixture
def agent(session):
    return add_agent(session)


@pytest.fixture
def biller_service(session):
    return add_biller_service(session)


def reset(engine):
    """Empty every table (used around the tests that commit for real)."""
    names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def committed(engine):
    """A customer and a biller service, committed for real. Returns their ids."""
    reset(engine)
    with Session(engine) as s:
        level = add_level(s)
        customer = add_customer(s, level, 1)
        service = add_biller_service(s)
        s.commit()
        ids = {"customer_id": customer.id, "biller_service_id": service.id}
    yield ids
    reset(engine)
