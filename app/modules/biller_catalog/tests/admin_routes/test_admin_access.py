"""Every admin route is for Admins only: 401 without a token, 403 for every
other role. Nothing is written or audited for a refused caller."""

import pytest

from app.modules.biller_catalog.tests.admin_routes.support import REASON, audits
from app.modules.biller_catalog.tests.support import caller

ROUTES = [
    ("post", "/admin/billers", {"name": "GasCo", "integration_key": "gasco", "reason": REASON}),
    ("patch", "/admin/billers/1", {"name": "X", "reason": REASON}),
    ("post", "/admin/billers/1/disable", {"reason": REASON}),
    ("post", "/admin/billers/1/enable", {"reason": REASON}),
    (
        "post",
        "/admin/billers/1/services",
        {
            "name": "S",
            "fee_rule_id": 1,
            "min_amount": "1.00",
            "max_amount": "2.00",
            "required_fields": [],
            "reason": REASON,
        },
    ),
    ("patch", "/admin/services/1", {"name": "X", "reason": REASON}),
    ("post", "/admin/services/1/disable", {"reason": REASON}),
    ("post", "/admin/services/1/enable", {"reason": REASON}),
    (
        "put",
        "/admin/fee-rules/1",
        {"fee_type": "Fixed", "fixed_amount": "2.00", "reason": REASON},
    ),
    (
        "put",
        "/admin/verification-levels/Basic/daily-limit",
        {"daily_limit": "1.00", "reason": REASON},
    ),
    ("post", "/admin/customers/1/verify", {"reason": REASON}),
    ("get", "/admin/daily-totals?day=2026-12-15", None),
]
IDS = [f"{method} {url}" for method, url, _ in ROUTES]


def call(client, method, url, body):
    if body is None:
        return client.request(method.upper(), url)
    return client.request(method.upper(), url, json=body)


@pytest.mark.parametrize(("method", "url", "body"), ROUTES, ids=IDS)
def test_without_a_token_every_route_gives_401(make_client, method, url, body):
    assert call(make_client(), method, url, body).status_code == 401


@pytest.mark.parametrize("role", ["Customer", "Agent", "SupportEmployee"])
@pytest.mark.parametrize(("method", "url", "body"), ROUTES, ids=IDS)
def test_a_caller_who_is_not_an_admin_gets_403(session, make_client, role, method, url, body):
    response = call(make_client(caller(role)), method, url, body)

    assert response.status_code == 403
    assert audits(session) == []
