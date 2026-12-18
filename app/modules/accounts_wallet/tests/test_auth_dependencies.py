"""Authentication checks account status after lazy block expiration."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import app.shared.auth.dependencies as auth_dependencies
import app.shared.auth.jwt as jwt_module
import jwt
import pytest
from app.modules.accounts_wallet.models import User
from app.modules.accounts_wallet.services import account_status_service
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture
def test_session_factory(engine, monkeypatch):
    """Use only the existing isolated TEST_DATABASE_URL-backed engine."""
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)
    return factory


@pytest.fixture
def make_user(test_session_factory):
    created_ids = []

    def create_user(
        *,
        status="Active",
        blocked_until=None,
        block_reason=None,
        velocity_blocked_until=None,
        velocity_block_reason=None,
    ):
        token = uuid4().hex
        user = User(
            role="Agent",
            full_name="Authentication test",
            phone_number=f"01{int(token[:8], 16) % 1_000_000_000:09d}",
            email=f"{token}@example.com",
            password_hash="test-password-hash",
            status=status,
            blocked_until=blocked_until,
            block_reason=block_reason,
            velocity_blocked_until=velocity_blocked_until,
            velocity_block_reason=velocity_block_reason,
            shop_name=f"Shop {token[:8]}",
            terminal_id=f"TERM-{token[:12]}",
        )
        with test_session_factory() as session:
            session.add(user)
            session.commit()
            user_id = user.id
        created_ids.append(user_id)
        return user_id

    yield create_user

    with test_session_factory() as session:
        for user_id in created_ids:
            user = session.get(User, user_id)
            if user is not None:
                session.delete(user)
        session.commit()


@pytest.fixture
def authenticate(monkeypatch):
    def call(user_id: int, session: Session) -> User:
        monkeypatch.setattr(
            auth_dependencies,
            "decode_access_token",
            lambda token: {"sub": str(user_id)} if token == "test-token" else {},
        )
        return auth_dependencies.get_current_user("test-token", session)

    return call


def _past() -> datetime:
    return datetime.now(UTC) - timedelta(seconds=1)


def _future() -> datetime:
    return datetime.now(UTC) + timedelta(minutes=5)


def test_expired_support_block_allows_authentication(
    test_session_factory, make_user, authenticate
):
    user_id = make_user(
        status="Blocked",
        blocked_until=_past(),
        block_reason="Expired Support block",
    )
    session = test_session_factory()
    stale_user = session.get(User, user_id)
    assert stale_user.status == "Blocked"
    transaction_calls = []
    session.commit = lambda: transaction_calls.append("commit")
    session.rollback = lambda: transaction_calls.append("rollback")

    authenticated = authenticate(user_id, session)

    assert authenticated is stale_user
    assert authenticated.status == "Active"
    assert authenticated.blocked_until is None
    assert authenticated.block_reason is None
    assert transaction_calls == []
    session.close()


def test_expired_velocity_block_allows_authentication(
    test_session_factory, make_user, authenticate
):
    user_id = make_user(
        status="Blocked",
        velocity_blocked_until=_past(),
        velocity_block_reason="Expired Velocity block",
    )
    with test_session_factory() as session:
        authenticated = authenticate(user_id, session)
        assert authenticated.status == "Active"
        assert authenticated.velocity_blocked_until is None
        assert authenticated.velocity_block_reason is None


@pytest.mark.parametrize(
    "fields",
    [
        {"blocked_until": _future(), "block_reason": "Support block"},
        {
            "velocity_blocked_until": _future(),
            "velocity_block_reason": "Velocity block",
        },
    ],
)
def test_active_block_source_still_rejects_authentication(
    test_session_factory, make_user, authenticate, fields
):
    user_id = make_user(status="Blocked", **fields)

    with test_session_factory() as session, pytest.raises(HTTPException) as error:
        authenticate(user_id, session)

    assert error.value.status_code == 403


@pytest.mark.parametrize(
    "fields",
    [
        {
            "blocked_until": _past(),
            "block_reason": "Expired Support block",
            "velocity_blocked_until": _future(),
            "velocity_block_reason": "Active Velocity block",
        },
        {
            "blocked_until": _future(),
            "block_reason": "Active Support block",
            "velocity_blocked_until": _past(),
            "velocity_block_reason": "Expired Velocity block",
        },
    ],
)
def test_one_expired_source_with_another_active_source_still_rejects(
    test_session_factory, make_user, authenticate, fields
):
    user_id = make_user(status="Blocked", **fields)

    with test_session_factory() as session, pytest.raises(HTTPException) as error:
        authenticate(user_id, session)

    assert error.value.status_code == 403


def test_legacy_blocked_user_remains_rejected(
    test_session_factory, make_user, authenticate
):
    user_id = make_user(status="Blocked")

    with test_session_factory() as session, pytest.raises(HTTPException) as error:
        authenticate(user_id, session)

    assert error.value.status_code == 403


def test_cleanup_failure_fails_closed(
    test_session_factory, make_user, authenticate, monkeypatch
):
    user_id = make_user(status="Active")
    session = test_session_factory()
    stale_user = session.get(User, user_id)
    assert stale_user.status == "Active"

    with test_session_factory() as writer:
        persisted_user = writer.get(User, user_id)
        persisted_user.status = "Blocked"
        persisted_user.blocked_until = _future()
        persisted_user.block_reason = "Concurrent Support block"
        writer.commit()

    def fail(user_id_to_expire):
        assert user_id_to_expire == user_id
        raise RuntimeError("cleanup unavailable")

    monkeypatch.setattr(auth_dependencies, "expire_user_blocks", fail)
    with pytest.raises(HTTPException) as error:
        authenticate(user_id, session)

    assert error.value.status_code == 503
    assert session.is_active
    session.close()


def test_active_user_authentication_is_unchanged(
    test_session_factory, make_user, authenticate
):
    user_id = make_user(status="Active")

    with test_session_factory() as session:
        authenticated = authenticate(user_id, session)

    assert authenticated.id == user_id
    assert authenticated.status == "Active"


@pytest.fixture
def protected_client(monkeypatch, session):
    secret = "test-auth-secret"
    monkeypatch.setattr(jwt_module, "SECRET_KEY", secret)

    app = FastAPI()

    @app.get("/protected")
    def protected(user: User = Depends(auth_dependencies.get_current_user)):  # noqa: B008
        return {"id": user.id}

    app.dependency_overrides[auth_dependencies.get_db] = lambda: session
    return TestClient(app, raise_server_exceptions=False), secret


@pytest.mark.parametrize(
    "token_factory",
    [
        lambda secret: "abc",
        lambda secret: jwt.encode(
            {"sub": "1", "exp": datetime.now(UTC) - timedelta(minutes=1)},
            secret,
            algorithm="HS256",
        ),
        lambda secret: jwt.encode(
            {"sub": "1", "exp": datetime.now(UTC) + timedelta(minutes=5)},
            "wrong-secret",
            algorithm="HS256",
        ),
        lambda secret: jwt.encode(
            {"sub": "not-an-integer", "exp": datetime.now(UTC) + timedelta(minutes=5)},
            secret,
            algorithm="HS256",
        ),
    ],
)
def test_invalid_or_expired_tokens_return_401(protected_client, token_factory):
    client, secret = protected_client
    response = client.get(
        "/protected",
        headers={"Authorization": f"Bearer {token_factory(secret)}"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
