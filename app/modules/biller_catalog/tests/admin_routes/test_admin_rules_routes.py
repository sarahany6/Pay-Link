"""Admin routes for fees, limits, customer upgrade and the daily totals.

  PUT  /admin/fee-rules/{id}                          200 the whole rule
  PUT  /admin/verification-levels/{name}/daily-limit  200 the level's limit
  POST /admin/customers/{user_id}/verify              200 the customer's new level
  GET  /admin/daily-totals?day=YYYY-MM-DD             200 one row per biller

The fee rule test shows the brief's point: the next quote_fee uses the new
value at once, with no restart. Writes are audited like the catalog routes.
"""

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.modules.biller_catalog.tests.admin_routes.support import (
    REASON,
    assert_one_audit,
    audits,
)
from app.modules.biller_catalog.tests.support import insert_row
from app.modules.fees_commissions import quote_fee

CAIRO = ZoneInfo("Africa/Cairo")
TODAY = date(2026, 12, 15)
UNKNOWN_ID = 999_999


def quote(session, fee_rule_id, amount="350.00"):
    return quote_fee(
        session,
        fee_rule_id=fee_rule_id,
        bill_amount=Decimal(amount),
        today=TODAY,
    )


# ---- fee rules ----------------------------------------------------------------------------
def test_edit_fee_rule_is_used_by_the_next_quote_and_audited(
    session, admin_client, admin, catalog
):
    assert quote(session, catalog.fee_rule_id).fee == Decimal("2.50")

    response = admin_client.put(
        f"/admin/fee-rules/{catalog.fee_rule_id}",
        json={"fee_type": "Fixed", "fixed_amount": "3.75", "reason": REASON},
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": catalog.fee_rule_id,
        "name": "Fixed 2.50",
        "fee_type": "Fixed",
        "fixed_amount": "3.75",
        "percentage": None,
        "minimum_fee": None,
        "tier_threshold": None,
        "low_tier_fee": None,
        "high_tier_fee": None,
        "promotion_start": None,
        "promotion_end": None,
    }
    assert quote(session, catalog.fee_rule_id).fee == Decimal("3.75")
    assert_one_audit(session, admin, "AdminEditFeeRule")


def test_edit_fee_rule_with_a_promotion(session, admin_client, admin, catalog):
    response = admin_client.put(
        f"/admin/fee-rules/{catalog.fee_rule_id}",
        json={
            "fee_type": "Fixed",
            "fixed_amount": "2.50",
            "promotion_start": "2026-12-14",
            "promotion_end": "2026-12-16",
            "reason": REASON,
        },
    )

    assert response.status_code == 200
    assert response.json()["promotion_start"] == "2026-12-14"
    assert quote(session, catalog.fee_rule_id).fee == Decimal("0.00")


@pytest.mark.parametrize(
    "body",
    [
        {"fee_type": "Fixed"},
        {"fee_type": "Fixed", "fixed_amount": "-1.00"},
        {"fee_type": "Fixed", "fixed_amount": "2.00", "percentage": "1.00"},
        {"fee_type": "Free"},
        {"fee_type": "Fixed", "fixed_amount": "2.00", "promotion_start": "2026-12-14"},
    ],
    ids=["missing amount", "negative", "value not used", "unknown type", "start only"],
)
def test_a_bad_fee_rule_gives_422_and_changes_nothing(session, admin_client, catalog, body):
    response = admin_client.put(
        f"/admin/fee-rules/{catalog.fee_rule_id}", json={**body, "reason": REASON}
    )

    assert response.status_code == 422
    assert quote(session, catalog.fee_rule_id).fee == Decimal("2.50")
    assert audits(session) == []


def test_edit_of_an_unknown_fee_rule_gives_404(session, admin_client, admin):
    response = admin_client.put(
        f"/admin/fee-rules/{UNKNOWN_ID}",
        json={"fee_type": "Fixed", "fixed_amount": "2.00", "reason": REASON},
    )

    assert response.status_code == 404
    assert audits(session) == []


# ---- daily limits -------------------------------------------------------------------------
def daily_limit_of(session, level_id):
    return session.scalar(
        text("SELECT daily_limit FROM verification_levels WHERE id = :id"), {"id": level_id}
    )


def test_edit_daily_limit_gives_200_and_audits_it(session, admin_client, admin, levels):
    response = admin_client.put(
        "/admin/verification-levels/Basic/daily-limit",
        json={"daily_limit": "6000.00", "reason": REASON},
    )

    assert response.status_code == 200
    assert response.json() == {"name": "Basic", "daily_limit": "6000.00"}
    assert daily_limit_of(session, levels.basic_id) == Decimal("6000.00")
    assert_one_audit(session, admin, "AdminEditDailyLimit")


@pytest.mark.parametrize("limit", ["0.00", "-5.00", "100.001"])
def test_a_bad_daily_limit_gives_422(session, admin_client, admin, levels, limit):
    response = admin_client.put(
        "/admin/verification-levels/Basic/daily-limit",
        json={"daily_limit": limit, "reason": REASON},
    )

    assert response.status_code == 422
    assert daily_limit_of(session, levels.basic_id) == Decimal("5000.00")
    assert audits(session) == []


def test_an_unknown_level_gives_404(session, admin_client, admin, levels):
    response = admin_client.put(
        "/admin/verification-levels/Gold/daily-limit",
        json={"daily_limit": "6000.00", "reason": REASON},
    )

    assert response.status_code == 404
    assert audits(session) == []


# ---- upgrade a customer -------------------------------------------------------------------
def level_name_of(session, user_id):
    return session.scalar(
        text(
            "SELECT v.name FROM users u JOIN verification_levels v "
            "ON v.id = u.verification_level_id WHERE u.id = :id"
        ),
        {"id": user_id},
    )


def test_verify_customer_gives_200_and_audits_it(session, admin_client, admin, customer_id):
    response = admin_client.post(f"/admin/customers/{customer_id}/verify", json={"reason": REASON})

    assert response.status_code == 200
    assert response.json() == {
        "user_id": customer_id,
        "verification_level": "Verified",
        "daily_limit": "30000.00",
    }
    assert level_name_of(session, customer_id) == "Verified"
    assert_one_audit(session, admin, "AdminUpgradeCustomer")


def test_verify_an_already_verified_customer_gives_409(session, admin_client, admin, customer_id):
    admin_client.post(f"/admin/customers/{customer_id}/verify", json={"reason": REASON})

    again = admin_client.post(f"/admin/customers/{customer_id}/verify", json={"reason": REASON})

    assert again.status_code == 409
    assert len(audits(session)) == 1


def test_verify_an_unknown_user_or_a_non_customer_gives_404(session, admin_client, admin, levels):
    unknown = admin_client.post(f"/admin/customers/{UNKNOWN_ID}/verify", json={"reason": REASON})
    not_customer = admin_client.post(f"/admin/customers/{admin.id}/verify", json={"reason": REASON})

    assert (unknown.status_code, not_customer.status_code) == (404, 404)
    assert audits(session) == []


# ---- daily totals -------------------------------------------------------------------------
def test_daily_totals_lists_every_biller_for_the_cairo_day(
    session, admin_client, catalog, customer_id
):
    insert_row(
        session,
        "payments",
        reference="PL-ADMIN-0001",
        idempotency_key="admin-key-1",
        customer_id=customer_id,
        biller_service_id=catalog.prepaid_id,
        bill_amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        state="Completed",
        created_at=datetime(2026, 12, 15, 9, 0, tzinfo=CAIRO),
    )

    response = admin_client.get("/admin/daily-totals", params={"day": "2026-12-15"})

    assert response.status_code == 200
    assert response.json() == [
        {
            "biller_id": catalog.aquaco_id,
            "biller_name": "AquaCo",
            "payments": 0,
            "bill_amount": "0.00",
            "fees": "0.00",
            "commissions": "0.00",
            "failures": 0,
        },
        {
            "biller_id": catalog.electroco_id,
            "biller_name": "ElectroCo",
            "payments": 1,
            "bill_amount": "350.00",
            "fees": "2.50",
            "commissions": "0.00",
            "failures": 0,
        },
    ]


def test_reading_daily_totals_writes_no_audit_record(session, admin_client, catalog):
    admin_client.get("/admin/daily-totals", params={"day": "2026-12-15"})

    assert audits(session) == []


@pytest.mark.parametrize("params", [{}, {"day": "15-12-2026"}, {"day": "2026-02-30"}])
def test_daily_totals_without_a_valid_day_gives_422(admin_client, admin, params):
    assert admin_client.get("/admin/daily-totals", params=params).status_code == 422
