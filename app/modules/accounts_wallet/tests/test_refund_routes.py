
from types import SimpleNamespace
from uuid import uuid4

import pytest
from app.modules.accounts_wallet.models import LedgerEntry, Refund
from app.modules.accounts_wallet.models.user import User
from app.modules.accounts_wallet.routes.refund_routes import router
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select


@pytest.fixture
def payment(session, customer, make_payment_fn):
    payment = make_payment_fn(session, customer.id, 1)
    payment.state = "Completed"
    session.flush()
    return payment


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(router)
    return application


def make_client(app, session, current_user):
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: current_user
    return TestClient(app)


def make_role_user(session, role, *, status="Active"):
    token = uuid4().hex

    user = User(
        role=role,
        full_name=f"Test {role}",
        phone_number=f"01{int(token[:8], 16) % 1_000_000_000:09d}",
        email=f"{role.lower()}-{token}@example.com",
        password_hash="test-password-hash",
        status=status,
    )

    session.add(user)
    session.flush()

    return user


def refund_payload(payment_id, amount="50.00"):
    return {
        "payment_id": payment_id,
        "amount": amount,
        "reason": "Customer requested a refund",
    }


def create_refund(client, payment_id, amount="50.00"):
    return client.post(
        "/refunds/request",
        json=refund_payload(payment_id, amount),
    )


def approve_refund(client, refund_id):
    return client.post(
        "/refunds/approve",
        json={
            "refund_id": refund_id,
            "decision_reason": "Refund approved",
        },
    )


def reject_refund(client, refund_id):
    return client.post(
        "/refunds/reject",
        json={
            "refund_id": refund_id,
            "decision_reason": "Refund rejected",
        },
    )


def credit_refund(client, refund_id):
    return client.post(
        "/refunds/credit",
        json={
            "refund_id": refund_id,
            "who": "Admin",
            "why": "Refund credited to customer wallet",
        },
    )


# ============================================================
# Refund Request Tests
# ============================================================

def test_customer_can_request_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    client = make_client(app, session, customer)

    response = create_refund(client, payment.id)

    assert response.status_code == 201

    data = response.json()

    assert data["payment_id"] == payment.id
    assert data["customer_id"] == customer.id
    assert data["amount"] == "50.00"
    assert data["status"] == "Requested"
    assert data["reason"] == "Customer requested a refund"


def test_customer_can_refund_the_full_bill_amount_not_the_fee(
    app, session, customer, wallet, payment
):
    client = make_client(app, session, customer)

    response = create_refund(client, payment.id, "100.00")

    assert response.status_code == 201
    data = response.json()
    assert data["amount"] == "100.00"

    refund = session.get(Refund, data["id"])
    assert refund is not None
    assert refund.amount == payment.bill_amount
    assert session.scalars(select(Refund)).all() == [refund]
    assert session.scalars(select(LedgerEntry)).all() == []


def test_request_for_a_nonexistent_payment_is_rejected_without_writes(
    app, session, customer, wallet, payment
):
    client = make_client(app, session, customer)

    response = create_refund(client, 999999, "1.00")

    assert response.status_code == 422
    assert session.scalars(select(Refund)).all() == []
    assert session.scalars(select(LedgerEntry)).all() == []


def test_customer_cannot_request_a_refund_for_another_customers_payment(
    app, session, customer, wallet, other_wallet, make_payment_fn
):
    other_payment = make_payment_fn(session, other_wallet.user_id, 2)
    other_payment.state = "Completed"
    session.flush()
    client = make_client(app, session, customer)

    response = create_refund(client, other_payment.id, "1.00")

    assert response.status_code == 422
    assert session.scalars(select(Refund)).all() == []
    assert session.scalars(select(LedgerEntry)).all() == []


@pytest.mark.parametrize("state", ["Initiated", "Failed", "Refunded"])
def test_customer_cannot_refund_a_payment_that_is_not_completed(
    app, session, customer, wallet, payment, state
):
    payment.state = state
    session.flush()
    client = make_client(app, session, customer)

    response = create_refund(client, payment.id, "1.00")

    assert response.status_code == 422
    assert session.scalars(select(Refund)).all() == []
    assert session.scalars(select(LedgerEntry)).all() == []


def test_refund_cannot_exceed_bill_amount_even_if_below_bill_plus_fee(
    app, session, customer, wallet, payment
):
    client = make_client(app, session, customer)

    response = create_refund(client, payment.id, "100.01")

    assert response.status_code == 422
    assert session.scalars(select(Refund)).all() == []
    assert session.scalars(select(LedgerEntry)).all() == []


def test_agent_cannot_request_refund(
    app,
    session,
    agent,
    payment,
):
    client = make_client(app, session, agent)

    response = create_refund(client, payment.id)

    assert response.status_code == 403


def test_admin_cannot_request_refund(
    app,
    session,
    customer,
    payment,
):
    admin = SimpleNamespace(
        id=customer.id,
        role="Admin",
    )

    client = make_client(app, session, admin)

    response = create_refund(client, payment.id)

    assert response.status_code == 403


def test_request_refund_rejects_customer_id_in_payload(
    app,
    session,
    customer,
    wallet,
    payment,
):
    client = make_client(app, session, customer)

    response = client.post(
        "/refunds/request",
        json={
            "payment_id": payment.id,
            "amount": "50.00",
            "reason": "Customer requested a refund",
            "customer_id": customer.id,
        },
    )

    assert response.status_code == 422


def test_duplicate_active_refund_request_returns_409(
    app,
    session,
    customer,
    wallet,
    payment,
):
    client = make_client(app, session, customer)

    first_response = create_refund(client, payment.id)
    second_response = create_refund(client, payment.id)

    assert first_response.status_code == 201
    assert second_response.status_code == 409


def test_refund_request_requires_valid_amount(
    app,
    session,
    customer,
    wallet,
    payment,
):
    client = make_client(app, session, customer)

    response = client.post(
        "/refunds/request",
        json={
            "payment_id": payment.id,
            "amount": "-10.00",
            "reason": "Invalid amount",
        },
    )

    assert response.status_code == 422


# ============================================================
# Refund Approval Tests
# ============================================================

def test_support_employee_can_approve_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    support = make_role_user(session, "SupportEmployee")
    support_client = make_client(app, session, support)

    response = approve_refund(support_client, refund_id)

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == refund_id
    assert data["status"] == "Approved"
    assert data["decided_by_user_id"] == support.id
    assert data["decision_reason"] == "Refund approved"


def test_inactive_support_employee_cannot_approve_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    support = make_role_user(
        session,
        "SupportEmployee",
        status="Blocked",
    )

    support_client = make_client(app, session, support)

    response = approve_refund(support_client, refund_id)

    assert response.status_code == 403


def test_customer_cannot_approve_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    response = approve_refund(customer_client, refund_id)

    assert response.status_code == 403


def test_approve_nonexistent_refund_returns_404(
    app,
    session,
):
    support = make_role_user(session, "SupportEmployee")

    client = make_client(app, session, support)

    response = approve_refund(client, 999999)

    assert response.status_code == 404


# ============================================================
# Refund Rejection Tests
# ============================================================

def test_support_employee_can_reject_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    support = make_role_user(session, "SupportEmployee")
    support_client = make_client(app, session, support)

    response = reject_refund(support_client, refund_id)

    assert response.status_code == 200

    data = response.json()

    assert data["status"] == "Rejected"
    assert data["decided_by_user_id"] == support.id
    assert data["decision_reason"] == "Refund rejected"


def test_customer_cannot_reject_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    response = reject_refund(customer_client, refund_id)

    assert response.status_code == 403


# ============================================================
# Refund Credit Tests
# ============================================================

def test_admin_can_credit_approved_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    support = make_role_user(session, "SupportEmployee")
    support_client = make_client(app, session, support)

    approval_response = approve_refund(support_client, refund_id)

    assert approval_response.status_code == 200

    admin = make_role_user(session, "Admin")
    admin_client = make_client(app, session, admin)

    response = credit_refund(admin_client, refund_id)

    assert response.status_code == 200

    data = response.json()

    assert data["created"] is True
    assert data["refund"]["status"] == "Approved"
    assert data["refund"]["credit_ledger_entry_id"] is not None
    assert data["entry"]["wallet_id"] == wallet.id
    assert data["entry"]["amount"] == "50.00"


def test_customer_cannot_credit_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    response = credit_refund(customer_client, refund_id)

    assert response.status_code == 403


def test_admin_cannot_credit_unapproved_refund(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    admin = make_role_user(session, "Admin")
    admin_client = make_client(app, session, admin)

    response = credit_refund(admin_client, refund_id)

    assert response.status_code == 409


def test_credit_same_refund_twice_is_idempotent(
    app,
    session,
    customer,
    wallet,
    payment,
):
    customer_client = make_client(app, session, customer)

    request_response = create_refund(customer_client, payment.id)

    assert request_response.status_code == 201

    refund_id = request_response.json()["id"]

    support = make_role_user(session, "SupportEmployee")
    support_client = make_client(app, session, support)

    approval_response = approve_refund(support_client, refund_id)

    assert approval_response.status_code == 200

    admin = make_role_user(session, "Admin")
    admin_client = make_client(app, session, admin)

    first_response = credit_refund(admin_client, refund_id)
    second_response = credit_refund(admin_client, refund_id)

    assert first_response.status_code == 200
    assert second_response.status_code == 200

    first_data = first_response.json()
    second_data = second_response.json()

    assert first_data["created"] is True
    assert second_data["created"] is False

    first_entry_id = first_data["entry"]["id"]
    second_entry_id = second_data["entry"]["id"]

    assert first_entry_id == second_entry_id

    entries = session.scalars(
        select(LedgerEntry).where(
            LedgerEntry.id == first_entry_id,
            LedgerEntry.wallet_id == wallet.id,
        )
    ).all()

    assert len(entries) == 1


def test_credit_nonexistent_refund_returns_404(
    app,
    session,
):
    admin = make_role_user(session, "Admin")

    client = make_client(app, session, admin)

    response = credit_refund(client, 999999)

    assert response.status_code == 404
