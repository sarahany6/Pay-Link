"""Database fixtures for the Fees and Commissions service tests.

Same safety rules as app/modules/payment_processing/tests/conftest.py: a
separate PostgreSQL database named by TEST_DATABASE_URL (its name must end in
"_test" and must differ from DATABASE_URL, so the development database can
never be touched), and every test runs inside a transaction that is rolled
back at the end. The session uses autoflush=False, exactly like SessionLocal
in the app.

The commissions table has foreign keys to payments, users and ledger_entries,
which belong to other modules. This module's own code must never import
another module, so the tests keep to two rules:
  - every module's *models* package is imported here only so that all tables
    are registered on Base.metadata and can be created (the same imports as
    migrations/env.py); no other module's class or service is used;
  - the rows those foreign keys need are written with plain SQL (insert_row),
    using only table and column names.
Like the other conftests, all tables are dropped and re-created at the start
and dropped at the end. Alembic is not used: migrations/env.py runs against
the app's engine (DATABASE_URL), which would be the development database.
"""

import itertools
import os
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Table registration only (see the module docstring): nothing from these
# packages is used by name.
import app.modules.accounts_wallet.models
import app.modules.biller_catalog.models
import app.modules.fraud_checks.models
import app.modules.notifications.models
import app.modules.payment_processing.models
import app.modules.reconciliation.models  # noqa: F401
from app.modules.fees_commissions import FeeRule
from app.shared.database import Base

PROMOTION_START = date(2026, 12, 10)
PROMOTION_END = date(2026, 12, 20)
SEEDED_AT = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
PAYMENT_FEE = Decimal("2.50")
COMMISSION_CREDIT = Decimal("1.00")  # 40% of the 2.50 fee


def insert_row(session, table, **values):
    """Insert one row with plain SQL and return its id.

    table and the column names come from the test code, never from input.
    """
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    statement = text(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) RETURNING id"
    )
    return session.execute(statement, values).scalar_one()


@dataclass(frozen=True)
class AgentPayment:
    """Ids of a completed agent payment and the agent's commission credit row."""

    payment_id: int
    agent_id: int
    ledger_entry_id: int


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


@pytest.fixture
def customer_id(session):
    level_id = insert_row(
        session, "verification_levels", name="Basic", daily_limit=Decimal("5000.00")
    )
    return insert_row(
        session,
        "users",
        role="Customer",
        full_name="Test Customer",
        phone_number="01000000001",
        email="customer@example.com",
        password_hash="test-password-hash",
        verification_level_id=level_id,
    )


@pytest.fixture
def agent_id(session):
    return insert_row(
        session,
        "users",
        role="Agent",
        full_name="Test Agent",
        phone_number="01000000099",
        email="agent@example.com",
        password_hash="test-password-hash",
        shop_name="Test Shop",
        terminal_id="TERM-0001",
    )


@pytest.fixture
def agent_wallet_id(session, agent_id):
    return insert_row(session, "wallets", user_id=agent_id)


@pytest.fixture
def biller_service_id(session, fixed_rule):
    biller_id = insert_row(
        session, "billers", name="TestBiller", integration_key="testbiller"
    )
    return insert_row(
        session,
        "biller_services",
        biller_id=biller_id,
        fee_rule_id=fixed_rule.id,
        name="Test service",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
    )


@pytest.fixture
def make_agent_payment(session, customer_id, agent_id, biller_service_id):
    """Return a function that stores a Completed agent payment (350.00 + 2.50 fee)."""
    numbers = itertools.count(1)

    def make():
        number = next(numbers)
        return insert_row(
            session,
            "payments",
            reference=f"PL-TEST-{number:04d}",
            idempotency_key=f"test-key-{number}",
            customer_id=customer_id,
            agent_id=agent_id,
            biller_service_id=biller_service_id,
            bill_amount=Decimal("350.00"),
            fee=PAYMENT_FEE,
            state="Completed",
            created_at=SEEDED_AT,
        )

    return make


@pytest.fixture
def make_commission_credit(session, agent_wallet_id):
    """Return a function that stores the agent's commission credit row of a payment.

    The same shape settle_funds writes: the agent's wallet, Available bucket,
    entry type Commission, with its own audit record.
    """

    def make(payment_id, amount=COMMISSION_CREDIT):
        audit_record_id = insert_row(
            session,
            "audit_records",
            action="SettleFunds",
            who="test",
            why="commission credit written by the test",
            occurred_at=SEEDED_AT,
            payment_id=payment_id,
        )
        return insert_row(
            session,
            "ledger_entries",
            wallet_id=agent_wallet_id,
            payment_id=payment_id,
            audit_record_id=audit_record_id,
            entry_type="Commission",
            bucket="Available",
            amount=amount,
            created_at=SEEDED_AT,
        )

    return make


@pytest.fixture
def agent_payment(make_agent_payment, make_commission_credit, agent_id):
    """A completed agent payment with its commission credit row, ready to record."""
    payment_id = make_agent_payment()
    return AgentPayment(
        payment_id=payment_id,
        agent_id=agent_id,
        ledger_entry_id=make_commission_credit(payment_id),
    )
