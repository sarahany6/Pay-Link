"""Focused tests for independent lazy block expiration."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from app.modules.accounts_wallet.models import User
from app.modules.accounts_wallet.services import account_status_service
from sqlalchemy.orm import Session, sessionmaker

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


@pytest.fixture
def independent_session_factory(engine, monkeypatch):
    """Bind the service's independent session to the isolated test database."""
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)
    return factory


@pytest.fixture
def make_user(independent_session_factory):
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
            full_name="Status test",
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
        with independent_session_factory() as session:
            session.add(user)
            session.commit()
            user_id = user.id
        created_ids.append(user_id)
        return user_id

    yield create_user

    with independent_session_factory() as session:
        for user_id in created_ids:
            user = session.get(User, user_id)
            if user is not None:
                session.delete(user)
        session.commit()


def read_state(session_factory, user_id):
    with session_factory() as session:
        user = session.get(User, user_id)
        return (
            user.status,
            user.blocked_until,
            user.block_reason,
            user.velocity_blocked_until,
            user.velocity_block_reason,
        )


def test_no_expired_blocks_does_not_change_or_commit(
    independent_session_factory, make_user, monkeypatch
):
    future = NOW + timedelta(minutes=5)
    user_id = make_user(
        status="Blocked",
        blocked_until=future,
        block_reason="Support review",
        velocity_blocked_until=future,
        velocity_block_reason="Velocity threshold",
    )
    commits = []
    real_factory = account_status_service.SessionLocal

    def tracked_factory():
        session = real_factory()
        real_commit = session.commit

        def commit():
            commits.append(True)
            real_commit()

        session.commit = commit
        return session

    monkeypatch.setattr(account_status_service, "SessionLocal", tracked_factory)

    assert not account_status_service.expire_user_blocks(user_id, now=NOW)
    assert commits == []
    assert read_state(independent_session_factory, user_id) == (
        "Blocked",
        future,
        "Support review",
        future,
        "Velocity threshold",
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"blocked_until": NOW - timedelta(seconds=1), "block_reason": "Support"},
            ("Active", None, None, None, None),
        ),
        (
            {
                "velocity_blocked_until": NOW - timedelta(seconds=1),
                "velocity_block_reason": "Velocity",
            },
            ("Active", None, None, None, None),
        ),
        (
            {
                "blocked_until": NOW - timedelta(seconds=1),
                "block_reason": "Support",
                "velocity_blocked_until": NOW - timedelta(seconds=1),
                "velocity_block_reason": "Velocity",
            },
            ("Active", None, None, None, None),
        ),
    ],
)
def test_expired_sources_are_cleared(
    independent_session_factory, make_user, fields, expected
):
    user_id = make_user(status="Blocked", **fields)

    assert account_status_service.expire_user_blocks(user_id, now=NOW)
    assert read_state(independent_session_factory, user_id) == expected


def test_expired_support_block_preserves_active_velocity_block(
    independent_session_factory, make_user
):
    future = NOW + timedelta(minutes=5)
    user_id = make_user(
        status="Blocked",
        blocked_until=NOW - timedelta(seconds=1),
        block_reason="Expired Support block",
        velocity_blocked_until=future,
        velocity_block_reason="Active Velocity block",
    )

    assert account_status_service.expire_user_blocks(user_id, now=NOW)
    assert read_state(independent_session_factory, user_id) == (
        "Blocked",
        None,
        None,
        future,
        "Active Velocity block",
    )


def test_expired_velocity_block_preserves_active_support_block(
    independent_session_factory, make_user
):
    future = NOW + timedelta(minutes=5)
    user_id = make_user(
        status="Blocked",
        blocked_until=future,
        block_reason="Active Support block",
        velocity_blocked_until=NOW - timedelta(seconds=1),
        velocity_block_reason="Expired Velocity block",
    )

    assert account_status_service.expire_user_blocks(user_id, now=NOW)
    assert read_state(independent_session_factory, user_id) == (
        "Blocked",
        future,
        "Active Support block",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({"block_reason": "Support block"}, "Blocked"),
        ({"velocity_block_reason": "Velocity block"}, "Blocked"),
    ],
)
def test_reason_without_expiry_preserves_block(
    independent_session_factory, make_user, fields, status
):
    user_id = make_user(status=status, **fields)

    assert not account_status_service.expire_user_blocks(user_id, now=NOW)
    assert read_state(independent_session_factory, user_id) == (
        status,
        None,
        fields.get("block_reason"),
        None,
        fields.get("velocity_block_reason"),
    )


def test_legacy_blocked_user_without_source_remains_blocked(
    independent_session_factory, make_user
):
    user_id = make_user(status="Blocked")

    assert not account_status_service.expire_user_blocks(user_id, now=NOW)
    assert read_state(independent_session_factory, user_id) == (
        "Blocked",
        None,
        None,
        None,
        None,
    )


def test_active_user_without_block_data_remains_active(
    independent_session_factory, make_user
):
    user_id = make_user(status="Active")

    assert not account_status_service.expire_user_blocks(user_id, now=NOW)
    assert read_state(independent_session_factory, user_id) == (
        "Active",
        None,
        None,
        None,
        None,
    )


def test_cleanup_commit_survives_business_session_rollback(
    independent_session_factory, make_user
):
    user_id = make_user(
        status="Blocked",
        blocked_until=NOW - timedelta(seconds=1),
        block_reason="Expired Support block",
    )
    business_session = independent_session_factory()
    business_user = business_session.get(User, user_id)
    business_user.full_name = "Uncommitted business change"

    assert account_status_service.expire_user_blocks(user_id, now=NOW)
    business_session.rollback()
    business_session.close()

    assert read_state(independent_session_factory, user_id) == (
        "Active",
        None,
        None,
        None,
        None,
    )
    with independent_session_factory() as session:
        assert session.get(User, user_id).full_name == "Status test"


def test_exception_rolls_back_and_closes_independent_session(
    engine, independent_session_factory, make_user, monkeypatch
):
    user_id = make_user(
        status="Blocked",
        blocked_until=NOW - timedelta(seconds=1),
        block_reason="Expired Support block",
    )
    tracked = {}

    class FailingSession(Session):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.rollback_called = False
            self.close_called = False
            tracked["session"] = self

        def commit(self):
            raise RuntimeError("simulated commit failure")

        def rollback(self):
            self.rollback_called = True
            super().rollback()

        def close(self):
            self.close_called = True
            super().close()

    monkeypatch.setattr(
        account_status_service,
        "SessionLocal",
        lambda: FailingSession(bind=engine),
    )

    with pytest.raises(RuntimeError, match="simulated commit failure"):
        account_status_service.expire_user_blocks(user_id, now=NOW)

    session = tracked["session"]
    assert session.rollback_called
    assert session.close_called
    assert read_state(independent_session_factory, user_id) == (
        "Blocked",
        NOW - timedelta(seconds=1),
        "Expired Support block",
        None,
        None,
    )
