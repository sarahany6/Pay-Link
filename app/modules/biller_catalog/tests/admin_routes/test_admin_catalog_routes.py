"""Admin routes for billers and services, and their audit records.

  POST  /admin/billers                         201 the new biller
  PATCH /admin/billers/{id}                    200 renamed
  POST  /admin/billers/{id}/disable | enable   200 switched off / on
  POST  /admin/billers/{id}/services           201 the new service
  PATCH /admin/services/{id}                   200 edited
  POST  /admin/services/{id}/disable | enable  200 switched off / on

Every write takes a reason and records one audit record: action
"Admin<What>", who "admin:<id>", why the reason, performed_by_user_id the
admin. A refused write (404, 409, 422) stores nothing and audits nothing.
Status codes: 404 unknown biller/service, 409 a name or key already used,
422 bad data (the detail says which field) or a blank reason.
"""

import pytest

from app.modules.biller_catalog import get_biller, get_service_for_payment
from app.modules.biller_catalog.tests.admin_routes.support import (
    REASON,
    assert_one_audit,
    audits,
)

UNKNOWN_ID = 999_999


def service_body(fee_rule_id, overrides=None):
    """A valid create-service body; overrides (a dict) replace its fields."""
    body = {
        "name": "Postpaid",
        "fee_rule_id": fee_rule_id,
        "min_amount": "1.00",
        "max_amount": "20000.00",
        "required_fields": ["account_number"],
        "reason": REASON,
    }
    body.update(overrides or {})
    return body


# ---- billers ------------------------------------------------------------------------------
def test_create_biller_gives_201_and_audits_it(session, admin_client, admin):
    response = admin_client.post(
        "/admin/billers", json={"name": "GasCo", "integration_key": "gasco", "reason": REASON}
    )

    assert response.status_code == 201
    body = response.json()
    assert body == {
        "id": body["id"],
        "name": "GasCo",
        "integration_key": "gasco",
        "is_active": True,
    }
    assert get_biller(session, body["id"]).name == "GasCo"
    assert_one_audit(session, admin, "AdminCreateBiller")


def test_create_biller_with_a_used_name_gives_409_and_no_audit(session, admin_client, catalog):
    response = admin_client.post(
        "/admin/billers",
        json={"name": "ElectroCo", "integration_key": "other", "reason": REASON},
    )

    assert response.status_code == 409
    assert audits(session) == []


def test_create_biller_with_a_blank_name_gives_422(session, admin_client):
    response = admin_client.post(
        "/admin/billers", json={"name": "  ", "integration_key": "gasco", "reason": REASON}
    )

    assert response.status_code == 422
    assert "name" in str(response.json()["detail"])
    assert audits(session) == []


@pytest.mark.parametrize("reason", ["", "   ", "x" * 256, None])
def test_a_write_without_a_usable_reason_gives_422(session, admin_client, catalog, reason):
    body = {"name": "GasCo", "integration_key": "gasco"}
    if reason is not None:
        body["reason"] = reason

    response = admin_client.post("/admin/billers", json=body)

    assert response.status_code == 422
    assert audits(session) == []


def test_the_reason_is_stored_without_outer_spaces(session, admin_client, admin):
    admin_client.post(
        "/admin/billers",
        json={"name": "GasCo", "integration_key": "gasco", "reason": f"  {REASON} "},
    )

    assert_one_audit(session, admin, "AdminCreateBiller", why=REASON)


def test_unknown_fields_in_the_body_give_422(session, admin_client):
    response = admin_client.post(
        "/admin/billers",
        json={"name": "GasCo", "integration_key": "gasco", "reason": REASON, "active": False},
    )

    assert response.status_code == 422


def test_rename_biller_gives_200_and_audits_it(session, admin_client, admin, catalog):
    response = admin_client.patch(
        f"/admin/billers/{catalog.electroco_id}", json={"name": "ElectroCo Egypt", "reason": REASON}
    )

    assert response.status_code == 200
    assert response.json()["name"] == "ElectroCo Egypt"
    assert get_biller(session, catalog.electroco_id).name == "ElectroCo Egypt"
    assert_one_audit(session, admin, "AdminRenameBiller")


def test_rename_to_another_billers_name_gives_409(session, admin_client, catalog):
    response = admin_client.patch(
        f"/admin/billers/{catalog.electroco_id}", json={"name": "AquaCo", "reason": REASON}
    )

    assert response.status_code == 409
    assert audits(session) == []


@pytest.mark.parametrize("action", ["disable", "enable"])
def test_unknown_biller_gives_404(session, admin_client, admin, action):
    response = admin_client.post(f"/admin/billers/{UNKNOWN_ID}/{action}", json={"reason": REASON})

    assert response.status_code == 404
    assert audits(session) == []


def test_rename_of_an_unknown_biller_gives_404(admin_client, admin):
    response = admin_client.patch(
        f"/admin/billers/{UNKNOWN_ID}", json={"name": "X", "reason": REASON}
    )

    assert response.status_code == 404


def test_disable_then_enable_a_biller_audits_both(session, admin_client, admin, catalog):
    disabled = admin_client.post(
        f"/admin/billers/{catalog.electroco_id}/disable", json={"reason": REASON}
    )

    assert disabled.status_code == 200
    assert disabled.json()["is_active"] is False
    assert get_service_for_payment(session, catalog.prepaid_id).is_active is False

    enabled = admin_client.post(
        f"/admin/billers/{catalog.electroco_id}/enable", json={"reason": "back online"}
    )

    assert enabled.status_code == 200
    assert enabled.json()["is_active"] is True
    assert [(record.action, record.why) for record in audits(session)] == [
        ("AdminDisableBiller", REASON),
        ("AdminEnableBiller", "back online"),
    ]


def test_a_biller_id_below_1_gives_422(admin_client, admin):
    response = admin_client.post("/admin/billers/0/disable", json={"reason": REASON})

    assert response.status_code == 422


# ---- services -----------------------------------------------------------------------------
def test_create_service_gives_201_and_audits_it(session, admin_client, admin, catalog):
    response = admin_client.post(
        f"/admin/billers/{catalog.electroco_id}/services", json=service_body(catalog.fee_rule_id)
    )

    assert response.status_code == 201
    body = response.json()
    assert body == {
        "id": body["id"],
        "biller_id": catalog.electroco_id,
        "name": "Postpaid",
        "fee_rule_id": catalog.fee_rule_id,
        "is_active": True,
        "min_amount": "1.00",
        "max_amount": "20000.00",
        "required_fields": ["account_number"],
    }
    assert get_service_for_payment(session, body["id"]).required_fields == ("account_number",)
    assert_one_audit(session, admin, "AdminCreateService")


def test_create_service_under_an_unknown_biller_gives_404(session, admin_client, catalog):
    response = admin_client.post(
        f"/admin/billers/{UNKNOWN_ID}/services", json=service_body(catalog.fee_rule_id)
    )

    assert response.status_code == 404
    assert audits(session) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"min_amount": "30.00", "max_amount": "20.00"},
        {"min_amount": "1.005"},
        {"required_fields": ["a", "a"]},
        {"fee_rule_id": UNKNOWN_ID},
    ],
    ids=["max below min", "3 places", "repeated field", "unknown fee rule"],
)
def test_create_service_with_bad_data_gives_422(session, admin_client, catalog, overrides):
    response = admin_client.post(
        f"/admin/billers/{catalog.electroco_id}/services",
        json=service_body(catalog.fee_rule_id, overrides),
    )

    assert response.status_code == 422
    assert audits(session) == []


def test_create_service_with_a_used_name_gives_409(session, admin_client, catalog):
    response = admin_client.post(
        f"/admin/billers/{catalog.electroco_id}/services",
        json=service_body(catalog.fee_rule_id, {"name": "Prepaid"}),
    )

    assert response.status_code == 409


def test_edit_service_changes_what_is_given_and_audits_it(session, admin_client, admin, catalog):
    response = admin_client.patch(
        f"/admin/services/{catalog.prepaid_id}",
        json={
            "max_amount": "15000.00",
            "required_fields": ["meter_number", "zone"],
            "reason": REASON,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["min_amount"], body["max_amount"]) == (
        "Prepaid",
        "5.00",
        "15000.00",
    )
    assert body["required_fields"] == ["meter_number", "zone"]
    assert_one_audit(session, admin, "AdminEditService")


def test_edit_service_with_nothing_to_change_gives_422(session, admin_client, catalog):
    response = admin_client.patch(f"/admin/services/{catalog.prepaid_id}", json={"reason": REASON})

    assert response.status_code == 422
    assert audits(session) == []


def test_edit_of_an_unknown_service_gives_404(admin_client, admin):
    response = admin_client.patch(
        f"/admin/services/{UNKNOWN_ID}", json={"name": "X", "reason": REASON}
    )

    assert response.status_code == 404


def test_disable_then_enable_a_service_audits_both(session, admin_client, admin, catalog):
    disabled = admin_client.post(
        f"/admin/services/{catalog.prepaid_id}/disable", json={"reason": REASON}
    )
    assert disabled.status_code == 200
    assert disabled.json()["is_active"] is False
    assert get_service_for_payment(session, catalog.prepaid_id).is_active is False

    enabled = admin_client.post(
        f"/admin/services/{catalog.prepaid_id}/enable", json={"reason": REASON}
    )
    assert enabled.json()["is_active"] is True
    assert [record.action for record in audits(session)] == [
        "AdminDisableService",
        "AdminEnableService",
    ]


@pytest.mark.parametrize("action", ["disable", "enable"])
def test_switching_an_unknown_service_gives_404(session, admin_client, admin, action):
    response = admin_client.post(
        f"/admin/services/{UNKNOWN_ID}/{action}", json={"reason": REASON}
    )

    assert response.status_code == 404
    assert audits(session) == []
