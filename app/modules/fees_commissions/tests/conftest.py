"""Database fixtures for the Fees and Commissions service tests.

Same safety rules as app/modules/payment_processing/tests/conftest.py: a
separate PostgreSQL database named by TEST_DATABASE_URL (its name must end in
"_test" and must differ from DATABASE_URL, so the development database can
never be touched), and every test runs inside a transaction that is rolled
back at the end. The session uses autoflush=False, exactly like SessionLocal
in the app.

One difference: this module must not import other modules, so only the
fee_rules table is created here. fee_rules has no foreign keys, so it can be
created on its own. It is created only if it is missing and it is never
dropped here: biller_services (another module) points to it, and the other
conftests already drop and re-create every table themselves.
"""

import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.modules.fees_commissions import FeeRule

PROMOTION_START = date(2026, 12, 10)
PROMOTION_END = date(2026, 12, 20)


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
    FeeRule.__table__.create(engine, checkfirst=True)
    yield engine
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
def make_rule(session):
    """Return a function that stores a FeeRule and flushes it (so it has an id)."""

    def make(name, fee_type, **columns):
        rule = FeeRule(name=name, fee_type=fee_type, **columns)
        session.add(rule)
        session.flush()
        return rule

    return make


@pytest.fixture
def fixed_rule(make_rule):
    """Electricity and water: 2.50 for any amount."""
    return make_rule("Fixed 2.50", "Fixed", fixed_amount=Decimal("2.50"))


@pytest.fixture
def mobile_rule(make_rule):
    """Mobile: 1.5% of the amount, never below 1.00."""
    return make_rule(
        "Mobile 1.5%",
        "Percentage",
        percentage=Decimal("1.50"),
        minimum_fee=Decimal("1.00"),
    )


@pytest.fixture
def internet_rule(make_rule):
    """Internet: 2.00 up to and including 200.00, 4.00 above it."""
    return make_rule(
        "Internet tiered",
        "Tiered",
        tier_threshold=Decimal("200.00"),
        low_tier_fee=Decimal("2.00"),
        high_tier_fee=Decimal("4.00"),
    )


@pytest.fixture
def promoted_rule(make_rule):
    """Fixed 2.50 with a promotion from 10 to 20 December 2026 (both included)."""
    return make_rule(
        "Fixed 2.50 with promotion",
        "Fixed",
        fixed_amount=Decimal("2.50"),
        promotion_start=PROMOTION_START,
        promotion_end=PROMOTION_END,
    )
