import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.accounts_wallet.routes import account_routes
from app.modules.accounts_wallet.services.exceptions import (
    InvalidUserData,
    WalletNotFound,
)
from app.shared.database.dependencies import get_db


@pytest.fixture
def client(session):
    app = FastAPI()
    app.include_router(account_routes.router)

    def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        yield test_client


def registration_payload(**overrides):
    data = {
        "full_name": "New Customer",
        "phone_number": "01012345678",
        "email": "newcustomer@example.com",
        "password": "StrongPass123!",
    }
    data.update(overrides)
    return data


def test_register_customer_success(client, basic_level):
    response = client.post(
        "/accounts/register",
        json=registration_payload(),
    )

    assert response.status_code == 201

    data = response.json()

    assert data["user_id"] > 0
    assert data["full_name"] == "New Customer"
    assert data["phone_number"] == "01012345678"
    assert data["email"] == "newcustomer@example.com"
    assert data["verification_level"] == "Basic"

    assert data["wallet"]["wallet_id"] > 0
    assert float(data["wallet"]["available_balance"]) == 0
    assert float(data["wallet"]["held_balance"]) == 0

    # Sensitive fields must not be returned.
    assert "password" not in data
    assert "password_hash" not in data
    assert "role" not in data


def test_register_duplicate_phone_returns_409(client, customer):
    response = client.post(
        "/accounts/register",
        json=registration_payload(
            phone_number=customer.phone_number,
            email="different@example.com",
        ),
    )

    assert response.status_code == 409


def test_register_duplicate_email_returns_409(client, customer):
    response = client.post(
        "/accounts/register",
        json=registration_payload(
            phone_number="01099998888",
            email=customer.email,
        ),
    )

    assert response.status_code == 409


def test_register_invalid_request_returns_422(client, basic_level):
    response = client.post(
        "/accounts/register",
        json=registration_payload(password="123"),
    )

    assert response.status_code == 422


def test_register_extra_fields_returns_422(client, basic_level):
    response = client.post(
        "/accounts/register",
        json=registration_payload(role="Admin"),
    )

    assert response.status_code == 422


def test_register_without_basic_level_returns_500(client):
    response = client.post(
        "/accounts/register",
        json=registration_payload(),
    )

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Required verification level is not configured"
    )


def test_register_invalid_user_data_returns_400(
    client, basic_level, monkeypatch
):
    def raise_invalid_user_data(*args, **kwargs):
        raise InvalidUserData("Invalid customer data")

    monkeypatch.setattr(
        account_routes,
        "register_customer",
        raise_invalid_user_data,
    )

    response = client.post(
        "/accounts/register",
        json=registration_payload(),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid customer data"


def test_register_wallet_not_found_returns_500(
    client, basic_level, monkeypatch
):
    def raise_wallet_not_found(*args, **kwargs):
        raise WalletNotFound("Wallet not found")

    monkeypatch.setattr(
        account_routes,
        "get_wallet_balances",
        raise_wallet_not_found,
    )

    response = client.post(
        "/accounts/register",
        json=registration_payload(),
    )

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Customer wallet could not be initialized"
    )
