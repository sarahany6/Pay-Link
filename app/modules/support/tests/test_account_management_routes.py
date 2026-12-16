"""Support account management routes: auth, success, errors, response shape.

The tests build a small FastAPI app with only this router. get_db is replaced by
the test session; get_current_user is replaced by the user a test wants to act
as (the same technique as the refund route tests), so require_role runs for real.
"""

from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.modules.accounts_wallet.services import account_status_service
from app.modules.support.routes import account_management_routes as routes
from app.modules.support.routes.account_management_routes import router
from app.modules.support.schemas.account_status import AccountStatusResponse
from app.modules.support.services.exceptions import (
    AccountAlreadyBlocked,
    AccountNotBlocked,
    InvalidBlockData,
    InvalidSupportEmployee,
    InvalidTargetRole,
    SupportModuleError,
    TargetUserNotFound,
)
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

BASE = "/support/accounts"
RESPONSE_FIELDS = {"id", "role", "status", "blocked_until", "block_reason"}
SENSITIVE_FIELDS = {
    "password_hash",
    "password",
    "email",
    "phone_number",
    "full_name",
    "verification_level_id",
    "shop_name",
    "terminal_id",
}


@pytest.fixture(autouse=True)
def isolate_account_status_session_factory(engine, monkeypatch):
    """Keep the independent expiry session bound to the isolated test DB."""
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)


def block_url(user_id):
    return f"{BASE}/{user_id}/block"


def unblock_url(user_id):
    return f"{BASE}/{user_id}/unblock"


def block_body(block_until, reason="Suspicious activity"):
    return {"reason": reason, "blocked_until": block_until.isoformat()}


def state(user):
    return user.status, user.blocked_until, user.block_reason


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(router)
    return application


@pytest.fixture
def make_client(app, session):
    """Return make_client(current_user) -> TestClient acting as that user.

    make_client(None) leaves get_current_user alone, so the real
    authentication runs (and rejects a request that has no token).

    The session.commit() first releases the fixtures' SAVEPOINT. Without it, a
    rollback inside the route (error paths) would also undo the users created
    by the fixtures, and the tests could not check that nothing changed.
    """

    def _make(current_user=None):
        session.commit()
        app.dependency_overrides[get_db] = lambda: session
        if current_user is not None:
            app.dependency_overrides[get_current_user] = lambda: current_user
        return TestClient(app)

    return _make


# --------------------------------------------------------------- block: success
@pytest.mark.parametrize(
    ("target_fixture", "role"), [("customer", "Customer"), ("agent", "Agent")]
)
def test_block_account(
    make_client, session, support, block_until, request, target_fixture, role
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(block_url(target.id), json=block_body(block_until))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == target.id
    assert body["role"] == role
    assert body["status"] == "Blocked"
    assert body["block_reason"] == "Suspicious activity"
    assert datetime.fromisoformat(body["blocked_until"]) == block_until

    session.refresh(target)
    assert state(target) == ("Blocked", block_until, "Suspicious activity")


def test_block_strips_the_reason(make_client, session, support, customer, block_until):
    client = make_client(support)

    response = client.post(
        block_url(customer.id), json=block_body(block_until, reason="  Fraud  ")
    )

    assert response.status_code == 200
    assert response.json()["block_reason"] == "Fraud"


# ------------------------------------------------------------ unblock: success
@pytest.mark.parametrize(
    ("target_fixture", "role"),
    [("blocked_customer", "Customer"), ("blocked_agent", "Agent")],
)
def test_unblock_account(
    make_client, session, support, request, target_fixture, role
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(unblock_url(target.id))

    assert response.status_code == 200
    assert response.json() == {
        "id": target.id,
        "role": role,
        "status": "Active",
        "blocked_until": None,
        "block_reason": None,
    }
    session.refresh(target)
    assert state(target) == ("Active", None, None)


@pytest.mark.parametrize("json_body", [None, {}])
def test_unblock_accepts_no_body_or_an_empty_body(
    make_client, support, blocked_customer, json_body
):
    client = make_client(support)

    response = client.post(unblock_url(blocked_customer.id), json=json_body)

    assert response.status_code == 200


def test_unblock_rejects_unexpected_body_fields(
    make_client, session, support, blocked_customer
):
    client = make_client(support)

    response = client.post(unblock_url(blocked_customer.id), json={"reason": "x"})

    assert response.status_code == 422
    session.refresh(blocked_customer)
    assert blocked_customer.status == "Blocked"


# -------------------------------------------------- authentication / authorization
@pytest.mark.parametrize("actor_fixture", ["customer", "agent", "admin"])
def test_other_roles_cannot_block(
    make_client, session, block_until, request, actor_fixture
):
    actor = request.getfixturevalue(actor_fixture)
    target = request.getfixturevalue("make_user")("Customer")
    client = make_client(actor)

    response = client.post(block_url(target.id), json=block_body(block_until))

    assert response.status_code == 403
    session.refresh(target)
    assert state(target) == ("Active", None, None)


@pytest.mark.parametrize("actor_fixture", ["customer", "agent", "admin"])
def test_other_roles_cannot_unblock(
    make_client, session, blocked_agent, request, actor_fixture
):
    actor = request.getfixturevalue(actor_fixture)
    client = make_client(actor)

    response = client.post(unblock_url(blocked_agent.id))

    assert response.status_code == 403
    session.refresh(blocked_agent)
    assert blocked_agent.status == "Blocked"


def test_missing_authentication_is_rejected(
    make_client, session, customer, blocked_customer, block_until
):
    client = make_client(None)  # the real get_current_user runs; no token is sent

    block_response = client.post(
        block_url(customer.id), json=block_body(block_until)
    )
    unblock_response = client.post(unblock_url(blocked_customer.id))

    assert block_response.status_code == 401
    assert unblock_response.status_code == 401
    session.refresh(customer)
    session.refresh(blocked_customer)
    assert customer.status == "Active"
    assert blocked_customer.status == "Blocked"


def test_inactive_support_employee_is_rejected(
    make_client, session, blocked_support, customer, blocked_agent, block_until
):
    # In production get_current_user already refuses a blocked user with 403.
    # Here it is replaced, so this proves the service check is a second barrier.
    client = make_client(blocked_support)

    block_response = client.post(
        block_url(customer.id), json=block_body(block_until)
    )
    unblock_response = client.post(unblock_url(blocked_agent.id))

    assert block_response.status_code == 403
    assert unblock_response.status_code == 403
    session.refresh(customer)
    session.refresh(blocked_agent)
    assert customer.status == "Active"
    assert blocked_agent.status == "Blocked"


def test_actor_comes_from_authentication_not_from_the_body(
    make_client, session, support, admin, customer, block_until
):
    client = make_client(support)
    body = block_body(block_until) | {"actor_id": admin.id}

    response = client.post(block_url(customer.id), json=body)

    assert response.status_code == 422
    session.refresh(customer)
    assert customer.status == "Active"


# ------------------------------------------------------------ forbidden targets
@pytest.mark.parametrize("target_fixture", ["admin", "other_support"])
def test_cannot_block_admin_or_support_employee(
    make_client, session, support, block_until, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(block_url(target.id), json=block_body(block_until))

    assert response.status_code == 403
    session.refresh(target)
    assert state(target) == ("Active", None, None)


@pytest.mark.parametrize("target_fixture", ["admin", "other_support"])
def test_cannot_unblock_admin_or_support_employee(
    make_client, support, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(unblock_url(target.id))

    assert response.status_code == 403


def test_support_employee_cannot_block_themselves(
    make_client, session, support, block_until
):
    client = make_client(support)

    response = client.post(block_url(support.id), json=block_body(block_until))

    assert response.status_code == 403
    session.refresh(support)
    assert support.status == "Active"


# ---------------------------------------------------------------- target not found
def test_block_unknown_user_returns_404(make_client, support, block_until):
    client = make_client(support)

    response = client.post(block_url(999_999), json=block_body(block_until))

    assert response.status_code == 404


def test_unblock_unknown_user_returns_404(make_client, support):
    client = make_client(support)

    response = client.post(unblock_url(999_999))

    assert response.status_code == 404


@pytest.mark.parametrize("bad_id", ["0", "-1", "abc", str(2**63)])
def test_invalid_path_id_returns_422(make_client, support, block_until, bad_id):
    client = make_client(support)

    block_response = client.post(block_url(bad_id), json=block_body(block_until))
    unblock_response = client.post(unblock_url(bad_id))

    assert block_response.status_code == 422
    assert unblock_response.status_code == 422


# ------------------------------------------------------ invalid reason / blocked_until
@pytest.mark.parametrize("reason", ["", "   ", "x" * 256, None, 123])
def test_invalid_reason_returns_422(
    make_client, session, support, customer, block_until, reason
):
    client = make_client(support)

    response = client.post(
        block_url(customer.id), json=block_body(block_until, reason=reason)
    )

    assert response.status_code == 422
    session.refresh(customer)
    assert state(customer) == ("Active", None, None)


@pytest.mark.parametrize(
    "bad_until",
    [
        "2000-01-01T00:00:00+00:00",  # in the past
        "2999-01-01T00:00:00",  # no timezone
        "not-a-date",
        None,
    ],
)
def test_invalid_blocked_until_returns_422(
    make_client, session, support, customer, bad_until
):
    client = make_client(support)

    response = client.post(
        block_url(customer.id),
        json={"reason": "Suspicious activity", "blocked_until": bad_until},
    )

    assert response.status_code == 422
    session.refresh(customer)
    assert state(customer) == ("Active", None, None)


@pytest.mark.parametrize(
    "body", [{}, {"reason": "Suspicious activity"}, {"blocked_until": "2999-01-01T00:00:00+00:00"}]
)
def test_missing_block_fields_return_422(make_client, support, customer, body):
    client = make_client(support)

    response = client.post(block_url(customer.id), json=body)

    assert response.status_code == 422


def test_missing_block_body_returns_422(make_client, support, customer):
    client = make_client(support)

    response = client.post(block_url(customer.id))

    assert response.status_code == 422


def test_extra_block_fields_return_422(
    make_client, session, support, customer, block_until
):
    client = make_client(support)
    body = block_body(block_until) | {"status": "Active"}

    response = client.post(block_url(customer.id), json=body)

    assert response.status_code == 422
    session.refresh(customer)
    assert customer.status == "Active"


# --------------------------------------------------------- already blocked / not blocked
def test_block_already_blocked_account_returns_409(
    make_client, session, support, blocked_customer, block_until
):
    original = state(blocked_customer)
    client = make_client(support)

    response = client.post(
        block_url(blocked_customer.id), json=block_body(block_until, reason="Again")
    )

    assert response.status_code == 409
    session.refresh(blocked_customer)
    assert state(blocked_customer) == original


def test_block_twice_through_the_api(
    make_client, support, customer, block_until
):
    client = make_client(support)
    first = client.post(block_url(customer.id), json=block_body(block_until))

    second = client.post(block_url(customer.id), json=block_body(block_until))

    assert first.status_code == 200
    assert second.status_code == 409


@pytest.mark.parametrize("target_fixture", ["customer", "agent"])
def test_unblock_active_account_returns_409(
    make_client, session, support, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(unblock_url(target.id))

    assert response.status_code == 409
    session.refresh(target)
    assert state(target) == ("Active", None, None)


def test_block_then_unblock_then_block_through_the_api(
    make_client, support, agent, block_until
):
    client = make_client(support)

    assert client.post(block_url(agent.id), json=block_body(block_until)).status_code == 200
    assert client.post(unblock_url(agent.id)).status_code == 200
    assert client.post(block_url(agent.id), json=block_body(block_until)).status_code == 200


# ---------------------------------------------------- response never leaks sensitive data
@pytest.mark.parametrize("target_fixture", ["customer", "agent"])
def test_block_response_has_only_status_fields(
    make_client, support, block_until, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(block_url(target.id), json=block_body(block_until))

    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert not SENSITIVE_FIELDS & set(body)
    for secret in (target.password_hash, target.email, target.phone_number):
        assert secret not in response.text


@pytest.mark.parametrize("target_fixture", ["blocked_customer", "blocked_agent"])
def test_unblock_response_has_only_status_fields(
    make_client, support, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)
    client = make_client(support)

    response = client.post(unblock_url(target.id))

    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert not SENSITIVE_FIELDS & set(body)
    for secret in (target.password_hash, target.email, target.phone_number):
        assert secret not in response.text


def test_response_schema_declares_only_status_fields(customer):
    assert set(AccountStatusResponse.model_fields) == RESPONSE_FIELDS

    dumped = AccountStatusResponse.model_validate(customer).model_dump()

    assert set(dumped) == RESPONSE_FIELDS
    assert not SENSITIVE_FIELDS & set(dumped)


# --------------------------------------------- transaction handling and error mapping
def test_success_commits_and_error_rolls_back(
    make_client, session, support, customer, block_until, monkeypatch
):
    client = make_client(support)
    calls = []
    real_commit, real_rollback = session.commit, session.rollback

    def commit():
        calls.append("commit")
        real_commit()

    def rollback():
        calls.append("rollback")
        real_rollback()

    monkeypatch.setattr(session, "commit", commit)
    monkeypatch.setattr(session, "rollback", rollback)

    ok = client.post(block_url(customer.id), json=block_body(block_until))
    assert ok.status_code == 200
    assert calls == ["commit"]

    calls.clear()
    conflict = client.post(block_url(customer.id), json=block_body(block_until))
    assert conflict.status_code == 409
    assert calls == ["rollback"]


ERROR_STATUS = [
    (InvalidSupportEmployee("stub"), 403),
    (TargetUserNotFound("stub"), 404),
    (InvalidTargetRole("stub"), 403),
    (AccountAlreadyBlocked("stub"), 409),
    (AccountNotBlocked("stub"), 409),
    (InvalidBlockData("stub"), 422),
    (SupportModuleError("stub"), 500),
]


@pytest.mark.parametrize(("error", "expected_status"), ERROR_STATUS)
def test_block_service_errors_are_mapped(
    make_client, support, customer, block_until, monkeypatch, error, expected_status
):
    def raise_error(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(routes, "block_account", raise_error)
    client = make_client(support)

    response = client.post(block_url(customer.id), json=block_body(block_until))

    assert response.status_code == expected_status
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize(("error", "expected_status"), ERROR_STATUS)
def test_unblock_service_errors_are_mapped(
    make_client, support, customer, monkeypatch, error, expected_status
):
    def raise_error(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(routes, "unblock_account", raise_error)
    client = make_client(support)

    response = client.post(unblock_url(customer.id))

    assert response.status_code == expected_status
    assert isinstance(response.json()["detail"], str)


def test_unknown_support_error_hides_its_message(
    make_client, support, customer, monkeypatch
):
    def raise_error(*_args, **_kwargs):
        raise SupportModuleError("internal detail")

    monkeypatch.setattr(routes, "unblock_account", raise_error)
    client = make_client(support)

    response = client.post(unblock_url(customer.id))

    assert response.status_code == 500
    assert "internal detail" not in response.text
