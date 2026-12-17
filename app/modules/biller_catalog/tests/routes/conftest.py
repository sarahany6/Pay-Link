"""Fixtures for the biller catalog API route tests (stage 2).

They build on biller_catalog/tests/conftest.py (the rolled-back `session` and
`fee_rule_id`). make_client(user) builds a new app holding only the catalog
router, with these dependency overrides:

  get_db              the test session
  get_current_user    the chosen caller (no caller: the real authentication
                      runs, so no token -> 401)
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.biller_catalog.routes.catalog_routes import router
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
def catalog(session, fee_rule_id):
    """ElectroCo (two active services, one inactive), AquaCo, and closed ClosedCo."""
    electroco = add_biller(session, "ElectroCo")
    prepaid = add_service(session, electroco, fee_rule_id, "Prepaid")
    postpaid = add_service(
        session, electroco, fee_rule_id, "Postpaid",
        required_fields=("account_number", "national_id"),
        min_amount="1.00", max_amount="20000.00",
    )
    add_service(session, electroco, fee_rule_id, "Old", is_active=False)
    aquaco = add_biller(session, "AquaCo")
    add_service(session, aquaco, fee_rule_id, "Water")
    closed = add_biller(session, "ClosedCo", is_active=False)
    add_service(session, closed, fee_rule_id, "Bill")
    return SimpleNamespace(
        electroco_id=electroco.id,
        aquaco_id=aquaco.id,
        closed_id=closed.id,
        prepaid_id=prepaid.id,
        postpaid_id=postpaid.id,
    )
