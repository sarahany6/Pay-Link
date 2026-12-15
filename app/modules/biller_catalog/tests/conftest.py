"""Database fixtures for the Biller Catalog tests.

Same safety rules as the other modules' conftests: a separate PostgreSQL
database named by TEST_DATABASE_URL (its name must end in "_test" and must
differ from DATABASE_URL), every test runs inside a transaction that is
rolled back at the end, and the session uses autoflush=False like the app.

biller_services.fee_rule_id points to fee_rules (Fees and Commissions), so
the fee rule is written with plain SQL; every module's models package is
imported only to register its tables on Base.metadata.
"""

import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Table registration only.
import app.modules.accounts_wallet.models
import app.modules.biller_catalog.models
import app.modules.fees_commissions.models
import app.modules.fraud_checks.models
import app.modules.notifications.models
import app.modules.payment_processing.models
import app.modules.reconciliation.models  # noqa: F401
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
    session = Session(
        bind=connection, join_transaction_mode="create_savepoint", autoflush=False
    )
    yield session
    session.close()
    outer.rollback()
    connection.close()


@pytest.fixture
def fee_rule_id(session):
    return session.execute(
        text(
            "INSERT INTO fee_rules (name, fee_type, fixed_amount) "
            "VALUES ('Fixed 2.50', 'Fixed', 2.50) RETURNING id"
        )
    ).scalar_one()
