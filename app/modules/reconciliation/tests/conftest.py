"""Database fixtures for the Reconciliation tests.

Same safety rules as the other modules' conftests: a separate PostgreSQL
database named by TEST_DATABASE_URL (its name must end in "_test" and must
differ from DATABASE_URL, so the development database can never be touched),
every test runs inside a transaction that is rolled back at the end, and the
session uses autoflush=False, exactly like SessionLocal in the app.

Reconciliation code may talk to other modules only through their package
interface (app/modules/<name>/__init__.py). The tests keep to the same rule:
  - every module's *models* package is imported here only so that all tables
    are registered on Base.metadata and can be created;
  - users, billers, biller services, fee rules, wallets and system accounts
    are written with plain SQL (insert_row), using only table and column names;
  - payments are created and moved only through Payment Processing's public
    functions (create_payment, transition, complete_payment, fail_payment),
    and the money is held through the wallet's public top_up and hold_funds,
    so every payment that reached FundsHeld has a real hold, exactly as the
    pay-a-bill flow leaves it;
  - the states the public functions cannot leave a payment in (Failed is
    always followed by Refunded; Rejected needs the fraud flow) and the
    created_at / requery_count columns are set with a plain SQL UPDATE.

The parser tests need no database; only the fixtures below that ask for
`session` touch it.
"""

import itertools
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ROOT = str(Path(__file__).resolve().parents[4])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Table registration only (see the module docstring).
import app.modules.accounts_wallet.models
import app.modules.biller_catalog.models
import app.modules.fees_commissions.models
import app.modules.fraud_checks.models
import app.modules.notifications.models
import app.modules.payment_processing.models
import app.modules.reconciliation.models  # noqa: F401
from app.modules.accounts_wallet.services import (
    get_wallet_balances,
    hold_funds,
    top_up,
)
from app.modules.payment_processing import (
    complete_payment,
    create_payment,
    fail_payment,
    transition,
)
from app.shared.database import Base

D = Decimal
CAIRO = ZoneInfo("Africa/Cairo")
BUSINESS_DATE = date(2026, 12, 14)
RUN_DATE = date(2026, 12, 15)
INSIDE_DAY = datetime(2026, 12, 14, 12, 0, tzinfo=CAIRO)  # 10:00 UTC on the 14th
START_BALANCE = D("10000.00")
BILL = "100.00"
FEE = D("2.50")
SETUP = "system:test"
HEADER = "payment_reference,amount,status"

# States whose payment first goes to SentToBiller with a real transition
# (Failed is then forced, the others are reached for real).
AFTER_SEND = {"SentToBiller", "Unknown", "Completed", "Refunded", "Failed"}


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


def csv_text(*rows):
    """A settlement file: the header line, then one line per row."""
    lines = [HEADER, *(",".join(row) for row in rows)]
    return "\n".join(lines) + "\n"


def count_rows(session, table, **where):
    """How many rows of `table` match the given column values (plain SQL)."""
    condition = " AND ".join(f"{name} = :{name}" for name in where) or "TRUE"
    return session.execute(
        text(f"SELECT count(*) FROM {table} WHERE {condition}"), where
    ).scalar_one()


def state_of(session, payment_id):
    return session.execute(
        text("SELECT state FROM payments WHERE id = :id"), {"id": payment_id}
    ).scalar_one()


def status_reason_of(session, payment_id):
    return session.execute(
        text("SELECT status_reason FROM payments WHERE id = :id"), {"id": payment_id}
    ).scalar_one()


def history_triggers(session, payment_id):
    """(to_state, trigger_source) of every history row of the payment, in order."""
    return [
        tuple(row)
        for row in session.execute(
            text(
                "SELECT to_state, trigger_source FROM payment_state_changes "
                "WHERE payment_id = :id ORDER BY id"
            ),
            {"id": payment_id},
        )
    ]


@dataclass(frozen=True)
class World:
    """Ids of the rows every reconciliation test needs."""

    customer_id: int
    wallet_id: int
    biller_id: int
    service_id: int
    other_biller_id: int
    other_service_id: int


@dataclass(frozen=True)
class PaymentRef:
    id: int
    reference: str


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


def _biller_with_service(session, name, key):
    fee_rule_id = insert_row(
        session, "fee_rules", name=f"{name} fixed fee", fee_type="Fixed",
        fixed_amount=FEE,
    )
    biller_id = insert_row(session, "billers", name=name, integration_key=key)
    service_id = insert_row(
        session,
        "biller_services",
        biller_id=biller_id,
        fee_rule_id=fee_rule_id,
        name=f"{name} bill",
        min_amount=D("5.00"),
        max_amount=D("10000.00"),
    )
    return biller_id, service_id


@pytest.fixture
def world(session):
    """A customer with START_BALANCE available, ElectroCo and a second biller.

    The "Fee Income" system account is seeded too, because complete_payment
    credits the fee to it.
    """
    insert_row(session, "system_accounts", name="Fee Income")
    level_id = insert_row(
        session, "verification_levels", name="Basic", daily_limit=D("50000.00")
    )
    customer_id = insert_row(
        session,
        "users",
        role="Customer",
        full_name="Test Customer",
        phone_number="01000000001",
        email="customer@example.com",
        password_hash="test-password-hash",
        verification_level_id=level_id,
    )
    wallet_id = insert_row(session, "wallets", user_id=customer_id)
    top_up(
        session,
        wallet_id=wallet_id,
        amount=START_BALANCE,
        method="SimulatedCard",
        idempotency_key="setup-top-up",
        who=SETUP,
        why="test setup",
    )
    biller_id, service_id = _biller_with_service(session, "ElectroCo", "electroco")
    other_biller_id, other_service_id = _biller_with_service(
        session, "AquaCo", "aquaco"
    )
    return World(
        customer_id=customer_id,
        wallet_id=wallet_id,
        biller_id=biller_id,
        service_id=service_id,
        other_biller_id=other_biller_id,
        other_service_id=other_service_id,
    )


@pytest.fixture
def make_payment(session, world):
    """Return a function that stores a payment in `state` and returns its PaymentRef.

    Every payment past Initiated (except Rejected) has a real hold of bill + fee.
    Completed and Refunded are reached with complete_payment / fail_payment,
    so their money has really moved. created_at and requery_count are set last.
    """
    numbers = itertools.count(1)

    def make(
        state,
        *,
        bill_amount=BILL,
        biller_service_id=None,
        created_at=INSIDE_DAY,
        requery_count=0,
    ):
        number = next(numbers)
        payment, _ = create_payment(
            session,
            customer_id=world.customer_id,
            idempotency_key=f"rec-key-{number}",
            biller_service_id=biller_service_id or world.service_id,
            bill_amount=D(bill_amount),
            fee=FEE,
            customer_inputs={},
        )
        ref = PaymentRef(id=payment.id, reference=payment.reference)
        if state not in ("Initiated", "Rejected"):
            transition(session, ref.id, "FundsHeld", trigger_source=SETUP)
            hold_funds(
                session,
                wallet_id=world.wallet_id,
                payment_id=ref.id,
                amount=D(bill_amount) + FEE,
                who=SETUP,
                why="test setup",
                expire_blocks=False,
            )
        if state in AFTER_SEND:
            transition(session, ref.id, "SentToBiller", trigger_source=SETUP)
        if state == "Unknown":
            transition(session, ref.id, "Unknown", trigger_source=SETUP)
        elif state == "Completed":
            complete_payment(session, ref.id, trigger_source=SETUP)
        elif state == "Refunded":
            fail_payment(session, ref.id, trigger_source=SETUP, reason="setup refusal")
        forced = state if state in ("Failed", "Rejected") else None
        session.flush()
        session.execute(
            text(
                "UPDATE payments SET created_at = :created_at, "
                "requery_count = :requery_count, state = COALESCE(:forced, state) "
                "WHERE id = :id"
            ),
            {
                "created_at": created_at,
                "requery_count": requery_count,
                "forced": forced,
                "id": ref.id,
            },
        )
        session.expire_all()  # no object in the session keeps the old values
        return ref

    return make


@pytest.fixture
def balances(session, world):
    """Return a function giving the customer's (available, held) balances."""

    def read():
        result = get_wallet_balances(session, world.wallet_id)
        return result.available, result.held

    return read
