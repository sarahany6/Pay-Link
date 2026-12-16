"""Test-only session isolation for account block expiration."""

from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker


@pytest.fixture(autouse=True)
def isolate_payment_processing_expiration_session(request, monkeypatch):
    payment_tests = Path(__file__).parent / "modules" / "payment_processing" / "tests"
    test_path = Path(str(request.node.path)).resolve()
    if payment_tests.resolve() not in test_path.parents:
        return
    if not {"engine", "session", "committed"} & set(request.fixturenames):
        return

    from app.modules.accounts_wallet.services import account_status_service

    test_engine = request.getfixturevalue("engine")
    test_session_factory = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", test_session_factory)
