from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.modules.payment_processing.models import PaymentStateChange
from app.modules.support.routes.payment_support_routes import router
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

PAYMENT_FIELDS = {
    "id",
    "reference",
    "customer_id",
    "agent_id",
    "biller_service_id",
    "bill_amount",
    "fee",
    "total_amount",
    "state",
    "status_reason",
    "biller_reference",
    "created_at",
    "state_history",
}
HISTORY_FIELDS = {
    "id",
    "from_state",
    "to_state",
    "changed_at",
    "trigger_source",
    "reason",
}


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(router)
    return application


@pytest.fixture
def make_client(app, session):
    def _make(current_user=None):
        session.commit()
        app.dependency_overrides[get_db] = lambda: session
        if current_user is not None:
            app.dependency_overrides[get_current_user] = lambda: current_user
        return TestClient(app)

    return _make


def test_support_employee_can_search_payment_and_history(
    make_client, support, payment_with_history
):
    client = make_client(support)

    response = client.get(
        f"/support/payments/{payment_with_history.reference}"
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == PAYMENT_FIELDS
    assert body["id"] == payment_with_history.id
    assert body["reference"] == payment_with_history.reference
    assert body["customer_id"] == payment_with_history.customer_id
    assert body["agent_id"] is None
    assert body["biller_service_id"] == payment_with_history.biller_service_id
    assert body["bill_amount"] == "100.00"
    assert body["fee"] == "2.50"
    assert body["total_amount"] == "102.50"
    assert body["state"] == "Completed"
    assert body["status_reason"] == "Payment completed"
    assert body["biller_reference"] == "BILLER-REF-001"

    history = body["state_history"]
    assert len(history) == 3
    assert all(set(change) == HISTORY_FIELDS for change in history)
    assert [change["to_state"] for change in history] == [
        "Initiated",
        "FundsHeld",
        "Completed",
    ]
    changed_at = [
        datetime.fromisoformat(change["changed_at"]) for change in history
    ]
    assert changed_at == sorted(changed_at)
    assert history[0]["from_state"] is None
    assert history[0]["reason"] is None
    assert history[1]["reason"] is None
    assert "customer_inputs" not in body
    assert "idempotency_key" not in body
    assert "private-input" not in response.text
    assert "support-history-test-key" not in response.text


def test_missing_payment_returns_404(make_client, support):
    client = make_client(support)

    response = client.get("/support/payments/unknown-reference")

    assert response.status_code == 404


def test_unauthenticated_user_cannot_search_payment(
    make_client, payment_with_history
):
    client = make_client()

    response = client.get(
        f"/support/payments/{payment_with_history.reference}"
    )

    assert response.status_code == 401


@pytest.mark.parametrize("actor_fixture", ["customer", "agent", "admin"])
def test_users_without_support_role_are_forbidden(
    make_client, request, actor_fixture, payment_with_history
):
    actor = request.getfixturevalue(actor_fixture)
    client = make_client(actor)

    response = client.get(
        f"/support/payments/{payment_with_history.reference}"
    )

    assert response.status_code == 403


def test_inactive_support_employee_cannot_search_payment(
    make_client, blocked_support, payment_with_history
):
    client = make_client(blocked_support)

    response = client.get(
        f"/support/payments/{payment_with_history.reference}"
    )

    assert response.status_code == 403


def test_search_does_not_change_payment_or_history(
    make_client, session, support, payment_with_history
):
    before_state = payment_with_history.state
    before_history = session.scalars(
        select(PaymentStateChange)
        .where(PaymentStateChange.payment_id == payment_with_history.id)
        .order_by(PaymentStateChange.changed_at, PaymentStateChange.id)
    ).all()
    before_values = [
        (
            change.id,
            change.from_state,
            change.to_state,
            change.changed_at,
            change.trigger_source,
            change.reason,
        )
        for change in before_history
    ]
    client = make_client(support)

    response = client.get(
        f"/support/payments/{payment_with_history.reference}"
    )

    assert response.status_code == 200
    session.refresh(payment_with_history)
    after_history = session.scalars(
        select(PaymentStateChange)
        .where(PaymentStateChange.payment_id == payment_with_history.id)
        .order_by(PaymentStateChange.changed_at, PaymentStateChange.id)
    ).all()
    after_values = [
        (
            change.id,
            change.from_state,
            change.to_state,
            change.changed_at,
            change.trigger_source,
            change.reason,
        )
        for change in after_history
    ]

    assert payment_with_history.state == before_state
    assert after_values == before_values
