"""Fixtures for the admin API route tests (catalog, fees, limits, totals).

They build on biller_catalog/tests/conftest.py (the rolled-back `session` and
`fee_rule_id`). make_client(user) builds a new app holding only the admin
router, with these dependency overrides:

  get_db              the test session (the routes commit through it)
  get_current_user    the chosen caller (no caller: the real authentication
                      runs, so no token -> 401); require_role itself is real

Every write is audited with performed_by_user_id = the admin's id, a foreign
key to users, so the admin is a real users row (written with plain SQL, like
every row of another module in these tests). Callers that are refused (403)
need no row.
"""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.biller_catalog.routes.admin_routes import router
from app.modules.biller_catalog.tests.admin_routes.support import insert_row
from app.modules.biller_catalog.tests.support import add_biller, add_service
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db


@pytest.fixture
def make_client(session):
    def _make(current_user=None):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: session
        if current_user is not None:
            app.dependency_overrides[get_current_user] = lambda: current_user
        return TestClient(app)

    return _make


@pytest.fixture
def admin(session):
    admin_id = insert_row(
        session,
        "users",
        role="Admin",
        full_name="Test Admin",
        phone_number="01000000900",
        email="admin@example.com",
        password_hash="test-hash",
    )
    return SimpleNamespace(id=admin_id, role="Admin", status="Active")


@pytest.fixture
def admin_client(make_client, admin):
    return make_client(admin)


@pytest.fixture
def levels(session):
    return SimpleNamespace(
        basic_id=insert_row(
            session, "verification_levels", name="Basic", daily_limit=Decimal("5000.00")
        ),
        verified_id=insert_row(
            session, "verification_levels", name="Verified", daily_limit=Decimal("30000.00")
        ),
    )


@pytest.fixture
def customer_id(session, levels):
    return insert_row(
        session,
        "users",
        role="Customer",
        full_name="Admin Test Customer",
        phone_number="01000000901",
        email="admin-customer@example.com",
        password_hash="test-hash",
        verification_level_id=levels.basic_id,
    )


@pytest.fixture
def catalog(session, fee_rule_id):
    """ElectroCo with its Prepaid service, and AquaCo."""
    electroco = add_biller(session, "ElectroCo")
    prepaid = add_service(session, electroco, fee_rule_id, "Prepaid")
    aquaco = add_biller(session, "AquaCo")
    return SimpleNamespace(
        electroco_id=electroco.id,
        aquaco_id=aquaco.id,
        prepaid_id=prepaid.id,
        fee_rule_id=fee_rule_id,
    )
