"""Database fixtures for the Support tests.

Same approach as the Accounts and Wallet tests: a separate PostgreSQL database
named by TEST_DATABASE_URL (its name must end in "_test" and must differ from
DATABASE_URL), and every test runs inside a transaction that is rolled back.

The session uses join_transaction_mode="create_savepoint", so a session.commit()
made by a route or a test only releases a SAVEPOINT; nothing is really committed.
"""

import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Importing every module registers all tables on Base.metadata, so the foreign
# keys between modules resolve when the tables are created.
import app.modules.accounts_wallet
import app.modules.biller_catalog
import app.modules.fees_commissions
import app.modules.fraud_checks
import app.modules.notifications
import app.modules.payment_processing
import app.modules.reconciliation  # noqa: F401
from app.modules.accounts_wallet import User, VerificationLevel
from app.modules.biller_catalog.models.biller import Biller
from app.modules.biller_catalog.models.biller_service import BillerService
from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.shared.database import Base

# A recognisable value, so tests can prove it never appears in a response.
PASSWORD_HASH = "test-password-hash-must-never-be-exposed"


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
def fee_rule_id(session):
    return session.execute(
        text(
            "INSERT INTO fee_rules (name, fee_type, fixed_amount) "
            "VALUES ('Fixed 2.50', 'Fixed', 2.50) RETURNING id"
        )
    ).scalar_one()


@pytest.fixture
def basic_level(session):
    level = VerificationLevel(name="Basic", daily_limit=Decimal("5000.00"))
    session.add(level)
    session.flush()
    return level


@pytest.fixture
def block_until():
    """A timezone-aware datetime one week in the future."""
    return datetime.now(UTC) + timedelta(days=7)


@pytest.fixture
def make_user(session, basic_level):
    """Factory: make_user("Customer", status="Blocked", ...) -> flushed User.

    Gives every user a unique phone, email and (for agents) terminal id, and
    the fields each role needs to satisfy the users table constraints.
    """

    def _make(role, *, status="Active", blocked_until=None, block_reason=None):
        token = uuid4().hex
        extra = {}
        if role == "Customer":
            extra["verification_level_id"] = basic_level.id
        elif role == "Agent":
            extra["shop_name"] = f"Shop {token[:8]}"
            extra["terminal_id"] = f"TERM-{token[:12]}"

        user = User(
            role=role,
            full_name=f"Test {role}",
            phone_number=f"01{int(token[:8], 16) % 1_000_000_000:09d}",
            email=f"{role.lower()}-{token}@example.com",
            password_hash=PASSWORD_HASH,
            status=status,
            blocked_until=blocked_until,
            block_reason=block_reason,
            **extra,
        )
        session.add(user)
        session.flush()
        return user

    return _make


@pytest.fixture
def customer(make_user):
    return make_user("Customer")


@pytest.fixture
def agent(make_user):
    return make_user("Agent")


@pytest.fixture
def admin(make_user):
    return make_user("Admin")


@pytest.fixture
def support(make_user):
    """The active SupportEmployee who performs the actions."""
    return make_user("SupportEmployee")


@pytest.fixture
def other_support(make_user):
    """A second SupportEmployee, used as a (forbidden) target."""
    return make_user("SupportEmployee")


@pytest.fixture
def blocked_support(make_user):
    """A SupportEmployee whose own account is Blocked (an inactive actor)."""
    return make_user(
        "SupportEmployee",
        status="Blocked",
        blocked_until=datetime.now(UTC) + timedelta(days=30),
        block_reason="Fixture: blocked support employee",
    )


@pytest.fixture
def blocked_customer(make_user):
    return make_user(
        "Customer",
        status="Blocked",
        blocked_until=datetime.now(UTC) + timedelta(days=30),
        block_reason="Previous block",
    )


@pytest.fixture
def blocked_agent(make_user):
    return make_user(
        "Agent",
        status="Blocked",
        blocked_until=datetime.now(UTC) + timedelta(days=30),
        block_reason="Previous block",
    )


@pytest.fixture
def payment_with_history(session, customer, request):
    fee_rule_id_value = request.getfixturevalue("fee_rule_id")
    biller = Biller(
        name="Support Search Test Biller",
        integration_key="support-search-test",
    )
    session.add(biller)
    session.flush()

    service = BillerService(
        biller_id=biller.id,
        fee_rule_id=fee_rule_id_value,
        name="Support Search Test Service",
        min_amount=Decimal("1.00"),
        max_amount=Decimal("10000.00"),
        required_fields=[],
    )
    session.add(service)
    session.flush()

    created_at = datetime(2026, 1, 1, tzinfo=UTC)
    payment = Payment(
        reference="PAY-SUPPORT-HISTORY-001",
        idempotency_key="support-history-test-key",
        customer_id=customer.id,
        biller_service_id=service.id,
        customer_inputs={"account_number": "private-input"},
        bill_amount=Decimal("100.00"),
        fee=Decimal("2.50"),
        state="Completed",
        status_reason="Payment completed",
        biller_reference="BILLER-REF-001",
        created_at=created_at,
    )
    session.add(payment)
    session.flush()

    session.add_all(
        [
            PaymentStateChange(
                payment_id=payment.id,
                from_state="FundsHeld",
                to_state="Completed",
                changed_at=created_at + timedelta(minutes=2),
                trigger_source="biller_callback",
                reason="Payment confirmed",
            ),
            PaymentStateChange(
                payment_id=payment.id,
                from_state=None,
                to_state="Initiated",
                changed_at=created_at,
                trigger_source="customer_request",
                reason=None,
            ),
            PaymentStateChange(
                payment_id=payment.id,
                from_state="Initiated",
                to_state="FundsHeld",
                changed_at=created_at + timedelta(minutes=1),
                trigger_source="payment_flow",
                reason=None,
            ),
        ]
    )
    session.flush()
    return payment
