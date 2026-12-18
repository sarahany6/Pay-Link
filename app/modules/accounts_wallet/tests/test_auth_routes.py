from datetime import UTC, datetime, timedelta

import app.shared.auth.jwt as jwt_module
import pytest
from app.modules.accounts_wallet.routes import auth_routes, wallet_routes
from app.modules.accounts_wallet.services import account_status_service
from app.shared.auth.jwt import decode_access_token
from app.shared.database.dependencies import get_db
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def auth_app(monkeypatch, session, engine):
    secret = "test-login-secret-with-enough-length"
    monkeypatch.setattr(jwt_module, "SECRET_KEY", secret)

    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)

    app = FastAPI()
    app.include_router(auth_routes.router)
    app.include_router(wallet_routes.router)
    app.dependency_overrides[get_db] = lambda: session
    return TestClient(app)


@pytest.mark.parametrize("identifier_field", ["email", "phone_number"])
def test_login_returns_valid_bearer_token(
    auth_app, customer, identifier_field
):
    response = auth_app.post(
        "/auth/login",
        data={
            "username": getattr(customer, identifier_field),
            "password": "TestPassword123!",
        },
    )

    assert response.status_code == 200
    assert response.json()["token_type"] == "bearer"
    payload = decode_access_token(response.json()["access_token"])
    assert payload["sub"] == str(customer.id)


def test_wrong_password_and_unknown_user_have_same_401(auth_app, customer):
    wrong_password = auth_app.post(
        "/auth/login",
        data={"username": customer.email, "password": "WrongPassword123!"},
    )
    unknown = auth_app.post(
        "/auth/login",
        data={"username": "unknown@example.com", "password": "WrongPassword123!"},
    )

    assert wrong_password.status_code == 401
    assert unknown.status_code == 401
    assert wrong_password.json() == unknown.json()
    assert (
        wrong_password.headers["www-authenticate"]
        == unknown.headers["www-authenticate"]
        == "Bearer"
    )


def test_blocked_user_returns_403(auth_app, session, customer):
    customer.status = "Blocked"
    customer.blocked_until = datetime.now(UTC) + timedelta(minutes=5)
    customer.block_reason = "Support block"
    session.flush()

    response = auth_app.post(
        "/auth/login",
        data={"username": customer.email, "password": "TestPassword123!"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "User account is blocked"


def test_login_token_works_on_protected_wallet_endpoint(
    auth_app, customer, wallet
):
    login = auth_app.post(
        "/auth/login",
        data={"username": customer.email, "password": "TestPassword123!"},
    )

    response = auth_app.get(
        f"/wallets/{wallet.id}/balance",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )

    assert login.status_code == 200
    assert response.status_code == 200


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"username": "customer@example.com"},
        {"password": "TestPassword123!"},
    ],
)
def test_login_missing_fields_returns_422(auth_app, data):
    response = auth_app.post("/auth/login", data=data)
    assert response.status_code == 422
