"""Isolated database fixtures for Fraud Checks repository tests."""

import os
from decimal import Decimal

# Register every model before creating tables with cross-module foreign keys.
import app.modules.accounts_wallet
import app.modules.biller_catalog
import app.modules.fees_commissions
import app.modules.fraud_checks
import app.modules.notifications
import app.modules.payment_processing
import app.modules.reconciliation  # noqa: F401
import pytest
from app.modules.accounts_wallet import User, VerificationLevel
from app.modules.biller_catalog import Biller, BillerService
from app.modules.fees_commissions import FeeRule
from app.shared.database import Base
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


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

    test_engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.drop_all(test_engine)
    Base.metadata.create_all(test_engine)
    yield test_engine
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()


@pytest.fixture
def session(engine):
    connection = engine.connect()
    outer = connection.begin()
    db_session = Session(
        bind=connection, join_transaction_mode="create_savepoint", autoflush=False
    )
    yield db_session
    db_session.close()
    outer.rollback()
    connection.close()


def _add_level(session):
    level = VerificationLevel(name="Basic", daily_limit=Decimal("5000.00"))
    session.add(level)
    session.flush()
    return level


def _add_customer(session, level, number):
    user = User(
        role="Customer",
        full_name=f"Test Customer {number}",
        phone_number=f"0100000000{number}",
        email=f"customer{number}@example.com",
        password_hash="test-password-hash",
        verification_level_id=level.id,
    )
    session.add(user)
    session.flush()
    return user


def _add_biller_service(session):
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


@pytest.fixture
def basic_level(session):
    return _add_level(session)


@pytest.fixture
def customer(session, basic_level):
    return _add_customer(session, basic_level, 1)


@pytest.fixture
def other_customer(session, basic_level):
    return _add_customer(session, basic_level, 2)


@pytest.fixture
def agent(session):
    user = User(
        role="Agent",
        full_name="Test Agent",
        phone_number="01000000099",
        email="agent@example.com",
        password_hash="test-password-hash",
        shop_name="Test Shop",
        terminal_id="TERM-0001",
    )
    session.add(user)
    session.flush()
    return user


@pytest.fixture
def biller_service(session):
    return _add_biller_service(session)
