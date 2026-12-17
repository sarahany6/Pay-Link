"""The hard-case tests reuse the fixtures of the payment route tests."""

import pytest
from sqlalchemy.orm import sessionmaker

from app.modules.payment_processing.tests.conftest import *  # noqa: F401,F403
from app.modules.payment_processing.tests.routes.conftest import *  # noqa: F401,F403


@pytest.fixture(autouse=True)
def use_the_test_database_for_account_status(request, monkeypatch):
    """Same isolation as app/conftest.py gives the payment tests."""
    if not {"engine", "session", "committed"} & set(request.fixturenames):
        return
    from app.modules.accounts_wallet.services import account_status_service

    factory = sessionmaker(
        bind=request.getfixturevalue("engine"),
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)
