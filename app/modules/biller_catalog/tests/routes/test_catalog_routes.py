"""The biller catalog read routes (stage 2), for any logged-in user.

  GET /billers                        -> the active billers, sorted by name:
                                         id and name only (the integration key
                                         stays internal).
  GET /billers/{biller_id}/services   -> the active services of an active
                                         biller, sorted by name, with
                                         min_amount, max_amount and
                                         required_fields; 404 for an unknown
                                         or inactive biller.
401 without a token. The fee is not listed here: POST /payments/inquiry gives
it for a real bill.
"""

import pytest

from app.modules.biller_catalog.tests.support import caller

ROLES = ["Customer", "Agent", "Admin", "SupportEmployee"]


@pytest.mark.parametrize("role", ROLES)
def test_list_billers_gives_the_active_billers_by_name(make_client, catalog, role):
    response = make_client(caller(role)).get("/billers")

    assert response.status_code == 200
    assert response.json() == [
        {"id": catalog.aquaco_id, "name": "AquaCo"},
        {"id": catalog.electroco_id, "name": "ElectroCo"},
    ]


@pytest.mark.parametrize("role", ROLES)
def test_list_services_gives_the_active_services_with_their_required_fields(
    make_client, catalog, role
):
    response = make_client(caller(role)).get(f"/billers/{catalog.electroco_id}/services")

    assert response.status_code == 200
    assert response.json() == [
        {
            "id": catalog.postpaid_id,
            "name": "Postpaid",
            "min_amount": "1.00",
            "max_amount": "20000.00",
            "required_fields": ["account_number", "national_id"],
        },
        {
            "id": catalog.prepaid_id,
            "name": "Prepaid",
            "min_amount": "5.00",
            "max_amount": "10000.00",
            "required_fields": ["meter_number"],
        },
    ]


@pytest.mark.parametrize("which", ["unknown", "closed"])
def test_services_of_an_unknown_or_inactive_biller_give_404(make_client, catalog, which):
    biller_id = 999_999 if which == "unknown" else catalog.closed_id

    response = make_client(caller("Customer")).get(f"/billers/{biller_id}/services")

    assert response.status_code == 404
    assert response.json()["detail"] == "Biller not found"


def test_a_biller_id_below_1_gives_422(make_client):
    response = make_client(caller("Customer")).get("/billers/0/services")

    assert response.status_code == 422


@pytest.mark.parametrize("path", ["/billers", "/billers/1/services"])
def test_without_a_token_gives_401(make_client, path):
    response = make_client().get(path)  # no caller: the real authentication runs

    assert response.status_code == 401


def test_main_includes_the_catalog_routes():
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/billers" in paths
    assert "/billers/{biller_id}/services" in paths
