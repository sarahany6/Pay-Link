
"""Tests for wallet routes and role-based access control."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.accounts_wallet.routes import wallet_routes
from app.modules.accounts_wallet.services.exceptions import WalletNotFound
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db


@pytest.fixture
def app():
    """Create a test application with wallet routes."""
    application = FastAPI()
    application.include_router(wallet_routes.router)
    return application


def make_client(
    app: FastAPI,
    session,
    current_user,
) -> TestClient:
    """Override database and authentication dependencies."""
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: current_user

    return TestClient(app)


def make_user(user_id: int, role: str):
    """Create a lightweight user object for authorization tests."""
    return SimpleNamespace(
        id=user_id,
        role=role,
    )


def test_customer_can_view_own_wallet_balance(
    app,
    session,
    customer,
    wallet,
):
    client = make_client(app, session, customer)

    response = client.get(
        f"/wallets/{wallet.id}/balance"
    )

    assert response.status_code == 200

    response_data = response.json()

    assert response_data["wallet_id"] == wallet.id
    assert "available_balance" in response_data
    assert "held_balance" in response_data


def test_customer_cannot_view_another_users_wallet(
    app,
    session,
    customer,
    other_wallet,
):
    client = make_client(app, session, customer)

    response = client.get(
        f"/wallets/{other_wallet.id}/balance"
    )

    assert response.status_code == 403


def test_admin_can_view_any_wallet(
    app,
    session,
    customer,
    wallet,
):
    admin = make_user(
        user_id=customer.id,
        role="Admin",
    )

    client = make_client(app, session, admin)

    response = client.get(
        f"/wallets/{wallet.id}/balance"
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    "role",
    [
        "Agent",
        "SupportEmployee",
    ],
)
def test_non_customer_non_admin_cannot_view_wallet_balance(
    app,
    session,
    customer,
    wallet,
    role,
):
    user = make_user(
        user_id=customer.id,
        role=role,
    )

    client = make_client(app, session, user)

    response = client.get(
        f"/wallets/{wallet.id}/balance"
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("endpoint", "payload"),
    [
        (
            "/wallets/hold",
            {
                "wallet_id": 1,
                "payment_id": 1,
                "amount": "10.00",
                "who": "test",
                "why": "authorization test",
            },
        ),
        (
            "/wallets/release",
            {
                "wallet_id": 1,
                "payment_id": 1,
                "who": "test",
                "why": "authorization test",
            },
        ),
        (
            "/wallets/settle",
            {
                "wallet_id": 1,
                "payment_id": 1,
                "bill_amount": "10.00",
                "fee": "1.00",
                "who": "test",
                "why": "authorization test",
            },
        ),
    ],
)
@pytest.mark.parametrize(
    "role",
    [
        "Customer",
        "Agent",
        "SupportEmployee",
    ],
)
def test_non_admin_cannot_perform_wallet_operations(
    app,
    session,
    customer,
    endpoint,
    payload,
    role,
):
    user = make_user(
        user_id=customer.id,
        role=role,
    )

    client = make_client(app, session, user)

    response = client.post(
        endpoint,
        json=payload,
    )

    assert response.status_code == 403


def raise_wallet_not_found(*args, **kwargs):
    """Simulate a missing wallet after the authorization check."""
    raise WalletNotFound


@pytest.mark.parametrize(
    ("endpoint", "payload", "service_name"),
    [
        (
            "/wallets/hold",
            {
                "wallet_id": 1,
                "payment_id": 1,
                "amount": "10.00",
                "who": "test",
                "why": "admin authorization test",
            },
            "hold_funds",
        ),
        (
            "/wallets/release",
            {
                "wallet_id": 1,
                "payment_id": 1,
                "who": "test",
                "why": "admin authorization test",
            },
            "release_funds",
        ),
        (
            "/wallets/settle",
            {
                "wallet_id": 1,
                "payment_id": 1,
                "bill_amount": "10.00",
                "fee": "1.00",
                "who": "test",
                "why": "admin authorization test",
            },
            "settle_funds",
        ),
    ],
)
def test_admin_is_allowed_to_reach_wallet_operations(
    app,
    session,
    customer,
    endpoint,
    payload,
    service_name,
    monkeypatch,
):
    admin = make_user(
        user_id=customer.id,
        role="Admin",
    )

    monkeypatch.setattr(
        wallet_routes,
        service_name,
        raise_wallet_not_found,
    )

    client = make_client(app, session, admin)

    response = client.post(
        endpoint,
        json=payload,
    )

    # The mocked service raises WalletNotFound.
    # A 404 proves that the request passed the Admin permission check.
    assert response.status_code == 404
