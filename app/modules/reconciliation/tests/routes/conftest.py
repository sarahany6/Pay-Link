"""Fixtures for the reconciliation API route tests (stage 2).

They build on reconciliation/tests/conftest.py (the rolled-back `session`,
`world`, `make_payment`). make_client(user) builds a new app holding only the
reconciliation router; every outside piece is replaced with a FastAPI
dependency override:

  get_db              the test session (the routes commit through it)
  get_current_user    the chosen caller (no caller: the real authentication
                      runs, so no token -> 401); require_role itself is real.
                      admin_client's caller is a real Admin users row
                      (admin_id), because the routes audit with its id
  get_today           a fixed run date
  get_on_outcome      records every notification in `route_outcomes`, so no
                      test ever reaches the real SMS/push sender
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.reconciliation.routes.dependencies import get_on_outcome, get_today
from app.modules.reconciliation.routes.reconciliation_routes import router
from app.modules.reconciliation.tests.conftest import RUN_DATE, insert_row
from app.modules.reconciliation.tests.routes.support import caller
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db


@pytest.fixture
def route_outcomes():
    """Every PaymentOutcome the routes notified, in order."""
    return []


@pytest.fixture
def make_client(session, route_outcomes):
    def _make(current_user=None):
        # Fixture rows become part of the outer test transaction, so a
        # session.rollback() in a test removes only what a route did not commit.
        session.commit()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides.update(
            {
                get_db: lambda: session,
                get_today: lambda: RUN_DATE,
                get_on_outcome: lambda: route_outcomes.append,
            }
        )
        if current_user is not None:
            app.dependency_overrides[get_current_user] = lambda: current_user
        return TestClient(app)

    return _make


@pytest.fixture
def admin_id(session, world):
    """A real Admin users row: the routes write the admin's id into each
    audit record (performed_by_user_id is a foreign key to users.id)."""
    return insert_row(
        session,
        "users",
        role="Admin",
        full_name="Test Admin",
        phone_number="01000000099",
        email="admin@example.com",
        password_hash="test-password-hash",
    )


@pytest.fixture
def admin_client(make_client, admin_id):
    return make_client(caller("Admin", user_id=admin_id))
