from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.modules.accounts_wallet.models import LedgerEntry
from app.modules.accounts_wallet.routes.topup_routes import router
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(router)
    return application


def make_client(app, session, current_user):
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: current_user
    return TestClient(app)


def make_user(user_id, role):
    return SimpleNamespace(id=user_id, role=role)


def topup_payload(
    wallet_id,
    *,
    method="SimulatedCard",
    agent_id=None,
    key="TEST-TOPUP-001",
    amount="100.00",
):
    payload = {
        "wallet_id": wallet_id,
        "amount": amount,
        "method": method,
        "idempotency_key": key,
        "who": "TestUser",
        "why": "Testing wallet top-up",
    }

    if agent_id is not None:
        payload["agent_id"] = agent_id

    return payload


def test_customer_can_top_up_own_wallet(
    app,
    session,
    customer,
    wallet,
):
    client = make_client(
        app,
        session,
        customer,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(wallet.id),
    )

    assert response.status_code == 200

    data = response.json()

    assert data["created"] is True
    assert data["entry"]["wallet_id"] == wallet.id
    assert data["entry"]["entry_type"] == "TopUp"
    assert data["entry"]["bucket"] == "Available"
    assert data["entry"]["amount"] == "100.00"
    assert data["entry"]["top_up_method"] == "SimulatedCard"
    assert data["entry"]["agent_id"] is None
    assert data["entry"]["idempotency_key"] == "TEST-TOPUP-001"


def test_customer_cannot_top_up_another_wallet(
    app,
    session,
    customer,
    other_wallet,
):
    client = make_client(
        app,
        session,
        customer,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(other_wallet.id),
    )

    assert response.status_code == 403


def test_customer_cannot_use_agent_cash(
    app,
    session,
    customer,
    wallet,
    agent,
):
    client = make_client(
        app,
        session,
        customer,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            method="AgentCash",
            agent_id=agent.id,
        ),
    )

    assert response.status_code == 403


def test_agent_can_top_up_customer_wallet(
    app,
    session,
    agent,
    wallet,
):
    client = make_client(
        app,
        session,
        agent,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            method="AgentCash",
            agent_id=agent.id,
            key="AGENT-TOPUP-001",
        ),
    )

    assert response.status_code == 200

    data = response.json()

    assert data["created"] is True
    assert data["entry"]["wallet_id"] == wallet.id
    assert data["entry"]["top_up_method"] == "AgentCash"
    assert data["entry"]["agent_id"] == agent.id


def test_agent_cannot_use_simulated_card(
    app,
    session,
    agent,
    wallet,
):
    client = make_client(
        app,
        session,
        agent,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            method="SimulatedCard",
        ),
    )

    assert response.status_code == 403


def test_agent_cannot_use_another_agent_id(
    app,
    session,
    agent,
    customer,
    wallet,
):
    client = make_client(
        app,
        session,
        agent,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            method="AgentCash",
            agent_id=customer.id,
        ),
    )

    assert response.status_code == 403


def test_support_employee_cannot_top_up(
    app,
    session,
    customer,
    wallet,
):
    support = make_user(
        user_id=customer.id,
        role="SupportEmployee",
    )

    client = make_client(
        app,
        session,
        support,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(wallet.id),
    )

    assert response.status_code == 403


def test_admin_can_use_simulated_card(
    app,
    session,
    customer,
    wallet,
):
    admin = make_user(
        user_id=customer.id,
        role="Admin",
    )

    client = make_client(
        app,
        session,
        admin,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            key="ADMIN-TOPUP-001",
        ),
    )

    assert response.status_code == 200
    assert response.json()["created"] is True


def test_admin_can_use_agent_cash(
    app,
    session,
    customer,
    wallet,
    agent,
):
    admin = make_user(
        user_id=customer.id,
        role="Admin",
    )

    client = make_client(
        app,
        session,
        admin,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            method="AgentCash",
            agent_id=agent.id,
            key="ADMIN-AGENT-TOPUP-001",
        ),
    )

    assert response.status_code == 200
    assert response.json()["entry"]["agent_id"] == agent.id


def test_top_up_same_idempotency_key_returns_original_result(
    app,
    session,
    customer,
    wallet,
):
    client = make_client(
        app,
        session,
        customer,
    )

    payload = topup_payload(
        wallet.id,
        key="REPEAT-TOPUP-001",
    )

    first_response = client.post(
        "/wallets/top-up",
        json=payload,
    )

    second_response = client.post(
        "/wallets/top-up",
        json=payload,
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    first_data = first_response.json()
    second_data = second_response.json()

    assert first_data["created"] is True
    assert second_data["created"] is False

    assert (
        first_data["entry"]["id"]
        == second_data["entry"]["id"]
    )

    entries = session.scalars(
        select(LedgerEntry).where(
            LedgerEntry.wallet_id == wallet.id,
            LedgerEntry.idempotency_key == "REPEAT-TOPUP-001",
        )
    ).all()

    assert len(entries) == 1


def test_top_up_same_key_with_different_amount_returns_409(
    app,
    session,
    customer,
    wallet,
):
    client = make_client(
        app,
        session,
        customer,
    )

    first_response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            key="CONFLICT-TOPUP-001",
            amount="100.00",
        ),
    )

    second_response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            key="CONFLICT-TOPUP-001",
            amount="200.00",
        ),
    )

    assert first_response.status_code == 200
    assert second_response.status_code == 409


def test_top_up_nonexistent_wallet_returns_404(
    app,
    session,
    customer,
):
    client = make_client(
        app,
        session,
        customer,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(999999),
    )

    assert response.status_code == 404


def test_admin_cannot_use_agent_cash_with_non_agent_id(
    app,
    session,
    customer,
    wallet,
):
    admin = make_user(
        user_id=customer.id,
        role="Admin",
    )

    client = make_client(
        app,
        session,
        admin,
    )

    response = client.post(
        "/wallets/top-up",
        json=topup_payload(
            wallet.id,
            method="AgentCash",
            agent_id=customer.id,
            key="INVALID-AGENT-TOPUP-001",
        ),
    )

    assert response.status_code == 422
