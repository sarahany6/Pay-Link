"""Database fixtures for the Notifications tests (PostgreSQL).

Same approach as the Support tests: a separate database named by
TEST_DATABASE_URL (its name must end in "_test"), and every test runs inside
a transaction that is rolled back. Tests that do not use the session
fixture (templates, delivery, observers) need no database at all.
"""

import importlib
import os
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

_MODULE_PACKAGES = (
    "accounts_wallet",
    "biller_catalog",
    "fees_commissions",
    "payment_processing",
    "fraud_checks",
    "notifications",
    "reconciliation",
)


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

    # Importing every module registers all tables on Base.metadata.
    for package in _MODULE_PACKAGES:
        importlib.import_module(f"app.modules.{package}")
    from app.shared.database import Base

    test_engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.drop_all(test_engine)
    Base.metadata.create_all(test_engine)
    yield test_engine
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()


@pytest.fixture
def session(engine):
    """A session whose work is rolled back after the test."""
    connection = engine.connect()
    outer = connection.begin()
    test_session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield test_session
    test_session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def customer(session):
    from app.modules.accounts_wallet import User, VerificationLevel

    level = VerificationLevel(
        name=f"Level-{uuid4().hex[:8]}", daily_limit=Decimal("5000.00")
    )
    session.add(level)
    session.flush()

    token = uuid4().hex
    user = User(
        role="Customer",
        full_name="Test Customer",
        phone_number=f"01{int(token[:8], 16) % 1_000_000_000:09d}",
        email=f"customer-{token}@example.com",
        password_hash="test-password-hash",
        verification_level_id=level.id,
    )
    session.add(user)
    session.flush()
    return user
