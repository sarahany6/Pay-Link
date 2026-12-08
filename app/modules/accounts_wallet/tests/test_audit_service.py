
"""Tests for audit records: who did what, when and why."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.modules.accounts_wallet import AuditRecord
from app.modules.accounts_wallet.services import record_audit
from app.modules.accounts_wallet.services.exceptions import (
    AuditRecordError,
    InvalidAuditData,
)

NO_SUCH_ID = 999_999_999


def count_audits(session) -> int:
    return session.scalar(select(func.count()).select_from(AuditRecord))


def test_creates_record_with_actor_action_and_reason(session, customer):
    record = record_audit(
        session,
        action="TopUp",
        who=f"customer:{customer.id}",
        why="Card top-up",
        performed_by_user_id=customer.id,
    )

    assert record.id is not None
    assert record.action == "TopUp"
    assert record.who == f"customer:{customer.id}"
    assert record.why == "Card top-up"
    assert record.performed_by_user_id == customer.id
    assert record.payment_id is None
    assert count_audits(session) == 1


def test_system_actor_has_no_user(session):
    record = record_audit(
        session,
        action="Release",
        who="system:scheduler",
        why="Payment timeout",
    )

    assert record.id is not None
    assert record.performed_by_user_id is None


def test_default_timestamp_is_current_and_timezone_aware(session):
    before = datetime.now(UTC)

    record = record_audit(
        session,
        action="Hold",
        who="system:test",
        why="Payment started",
    )

    after = datetime.now(UTC)

    assert record.occurred_at.tzinfo is not None
    assert record.occurred_at.utcoffset() is not None
    assert before <= record.occurred_at <= after


def test_given_timestamp_is_kept(session):
    moment = datetime(
        2026, 1, 5, 10, 30,
        tzinfo=timezone(timedelta(hours=2)),
    )

    record = record_audit(
        session,
        action="Hold",
        who="system:test",
        why="Payment started",
        occurred_at=moment,
    )

    assert record.occurred_at == moment


def test_text_is_trimmed(session):
    record = record_audit(
        session,
        action="  TopUp ",
        who=" system:test ",
        why="  Card top-up   ",
    )

    assert record.action == "TopUp"
    assert record.who == "system:test"
    assert record.why == "Card top-up"


@pytest.mark.parametrize("field", ["action", "who", "why"])
@pytest.mark.parametrize("bad", ["", "   ", "\t\n"])
def test_blank_text_is_rejected(session, field, bad):
    values = {
        "action": "TopUp",
        "who": "system:test",
        "why": "Card top-up",
        field: bad,
    }

    with pytest.raises(InvalidAuditData, match="must not be blank"):
        record_audit(session, **values)

    assert count_audits(session) == 0


@pytest.mark.parametrize(
    ("field", "limit"),
    [
        ("action", 100),
        ("who", 100),
        ("why", 255),
    ],
)
def test_text_length_limit_is_enforced(session, field, limit):
    values = {
        "action": "TopUp",
        "who": "system:test",
        "why": "Card top-up",
    }

    record = record_audit(
        session,
        **{**values, field: "x" * limit},
    )

    assert len(getattr(record, field)) == limit

    with pytest.raises(InvalidAuditData, match="at most"):
        record_audit(
            session,
            **{**values, field: "x" * (limit + 1)},
        )


@pytest.mark.parametrize("field", ["action", "who", "why"])
def test_non_string_text_is_rejected(session, field):
    values = {
        "action": "TopUp",
        "who": "system:test",
        "why": "Card top-up",
        field: None,
    }

    with pytest.raises(InvalidAuditData, match="must be text"):
        record_audit(session, **values)


def test_naive_timestamp_is_rejected(session):
    naive_datetime = datetime(2026, 1, 5, 10, 30)

    with pytest.raises(InvalidAuditData, match="timezone-aware"):
        record_audit(
            session,
            action="Hold",
            who="system:test",
            why="Payment started",
            occurred_at=naive_datetime,
        )

    assert count_audits(session) == 0


def test_invalid_user_foreign_key_raises_audit_error(session):
    with pytest.raises(AuditRecordError):
        record_audit(
            session,
            action="TopUp",
            who="system:test",
            why="Invalid user",
            performed_by_user_id=NO_SUCH_ID,
        )

    assert count_audits(session) == 0


def test_invalid_payment_foreign_key_raises_audit_error(session):
    with pytest.raises(AuditRecordError):
        record_audit(
            session,
            action="Hold",
            who="system:test",
            why="Invalid payment",
            payment_id=NO_SUCH_ID,
        )

    assert count_audits(session) == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"performed_by_user_id": NO_SUCH_ID},
        {"payment_id": NO_SUCH_ID},
    ],
)
def test_failed_insert_does_not_undo_previous_work(session, bad):
    first = record_audit(
        session,
        action="Hold",
        who="system:test",
        why="First record",
    )

    with pytest.raises(AuditRecordError):
        record_audit(
            session,
            action="Hold",
            who="system:test",
            why="Invalid record",
            **bad,
        )

    assert session.get(AuditRecord, first.id) is not None

    second = record_audit(
        session,
        action="Release",
        who="system:test",
        why="Second record",
    )

    assert second.id is not None
    assert count_audits(session) == 2


def test_service_does_not_commit(session):
    record_audit(
        session,
        action="TopUp",
        who="system:test",
        why="Demo",
    )

    assert session.in_transaction()

    session.rollback()

    assert count_audits(session) == 0


def test_service_never_commits_or_rolls_back(session, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError(
            "record_audit must not commit or roll back"
        )

    monkeypatch.setattr(session, "commit", forbidden)
    monkeypatch.setattr(session, "rollback", forbidden)

    record_audit(
        session,
        action="Hold",
        who="system:test",
        why="Payment started",
    )

    with pytest.raises(AuditRecordError):
        record_audit(
            session,
            action="Hold",
            who="system:test",
            why="Invalid payment",
            payment_id=NO_SUCH_ID,
        )
