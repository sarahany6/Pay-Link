"""PostgreSQL fixtures for the Accounts and Wallet tests.

Isolation from the development database:
- Tests run only when TEST_DATABASE_URL is set; otherwise they are skipped.
- The database name must end in "_test" and must differ from the development
  database (DATABASE_URL in the environment or .env), otherwise the run fails.
- DATABASE_URL is overridden before any app module is imported, so the
  application's own engine can never point at the development database.

Each test runs in a transaction that is rolled back at the end. Services only
flush, so nothing a test writes is ever committed.
"""

import importlib
import os
import uuid
from collections.abc import Iterator

import pytest
from dotenv import dotenv_values, find_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

_TEST_URL = os.environ.get("TEST_DATABASE_URL")


def _identity(url: str) -> tuple[str | None, int | None, str | None]:
    parsed = make_url(url)
    return (parsed.host, parsed.port, parsed.database)


_DEV_URLS = [
    url
    for url in (
        os.environ.get("DATABASE_URL"),
        dotenv_values(find_dotenv(usecwd=True)).get("DATABASE_URL"),
    )
    if url
]

# Must happen before any `app` import (app/shared/database/session.py builds
# its engine at import time). The placeholder is never connected to.
os.environ["DATABASE_URL"] = (
    _TEST_URL or "postgresql+psycopg://unused@localhost/unused_test"
)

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
def engine() -> Iterator[Engine]:
    if not _TEST_URL:
        pytest.skip("TEST_DATABASE_URL is not set; PostgreSQL tests skipped")
    if not (make_url(_TEST_URL).database or "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must name a database ending in '_test'")
    if any(_identity(_TEST_URL) == _identity(url) for url in _DEV_URLS):
        pytest.fail("TEST_DATABASE_URL must differ from the development database")

    for package in _MODULE_PACKAGES:
        importlib.import_module(f"app.modules.{package}")
    from app.shared.database.base import Base

    test_engine = create_engine(_TEST_URL, future=True)
    Base.metadata.create_all(test_engine)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back after the test."""
    connection = engine.connect()
    outer = connection.begin()
    test_session = Session(
        bind=connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield test_session
    finally:
        test_session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def verification_level(session: Session):
    from app.modules.accounts_wallet import VerificationLevel

    level = VerificationLevel(
        name=f"level-{uuid.uuid4().hex[:10]}", daily_limit="5000.00"
    )
    session.add(level)
    session.flush()
    return level


@pytest.fixture
def customer(session: Session, verification_level):
    from app.modules.accounts_wallet import User

    token = uuid.uuid4().hex[:12]
    user = User(
        role="Customer",
        full_name="Test Customer",
        phone_number=f"t{token}",
        email=f"{token}@test.example",
        verification_level_id=verification_level.id,
    )
    session.add(user)
    session.flush()
    return user