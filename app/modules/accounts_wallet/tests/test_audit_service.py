from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.modules.accounts_wallet import AuditRecord
from app.modules.accounts_wallet.services import (
    AuditValidationError,
    AuditWriteError,
    record_audit,
)

NO_SUCH_ID = 999_999_999


def count_audits(session) -> int:
    return session.scalar(select(func.count()).select_from(AuditRecord))


def test_stores_actor_action_and_reason(session, customer):
    record = record_audit(
        session,
        action="TopUp",
        who="Customer",
        why="Card top-up",
        performed_by_user_id=customer.id,
    )
    stored = session.get(AuditRecord, record.id)
    assert record.id is not None
    assert (stored.action, stored.who, stored.why) == (
        "TopUp",
        "Customer",
        "Card top-up",
    )
    assert stored.performed_by_user_id == customer.id
    assert stored.payment_id is None


def test_system_actor_has_no_user(session):
    record = record_audit(session, action="Release", who="Scheduler", why="Timeout")
    assert record.performed_by_user_id is None


def test_default_timestamp_is_current_and_timezone_aware(session):
    before = datetime.now(UTC)
    record = record_audit(session, action="Hold", who="System", why="Payment")
    assert record.occurred_at.tzinfo is not None
    assert before <= record.occurred_at <= datetime.now(UTC)


def test_given_timestamp_is_kept(session):
    moment = datetime(2026, 1, 5, 10, 30, tzinfo=timezone(timedelta(hours=2)))
    record = record_audit(
        session, action="Hold", who="System", why="Payment", occurred_at=moment
    )
    assert session.get(AuditRecord, record.id).occurred_at == moment


def test_text_is_trimmed(session):
    record = record_audit(session, action="  Hold ", who=" System", why="Payment   ")
    assert (record.action, record.who, record.why) == ("Hold", "System", "Payment")


@pytest.mark.parametrize("field", ["action", "who", "why"])
@pytest.mark.parametrize("bad", ["", "   ", "\t\n"])
def test_blank_text_is_rejected(session, field, bad):
    values = {"action": "Hold", "who": "System", "why": "Payment", field: bad}
    with pytest.raises(AuditValidationError, match=field):
        record_audit(session, **values)
    assert count_audits(session) == 0


@pytest.mark.parametrize(
    ("field", "limit"), [("action", 100), ("who", 100), ("why", 255)]
)
def test_length_limit_is_exact(session, field, limit):
    values = {"action": "Hold", "who": "System", "why": "Payment"}
    record = record_audit(session, **{**values, field: "x" * limit})
    assert len(getattr(record, field)) == limit
    with pytest.raises(AuditValidationError, match=field):
        record_audit(session, **{**values, field: "x" * (limit + 1)})


def test_non_string_text_is_rejected(session):
    with pytest.raises(AuditValidationError, match="action"):
        record_audit(session, action=None, who="System", why="Payment")  # type: ignore[arg-type]


def test_naive_timestamp_is_rejected(session):
    with pytest.raises(AuditValidationError, match="timezone"):
        record_audit(
            session,
            action="Hold",
            who="System",
            why="Payment",
            occurred_at=datetime(2026, 1, 5, 10, 30),
        )
    assert count_audits(session) == 0


@pytest.mark.parametrize(
    "bad", [{"payment_id": NO_SUCH_ID}, {"performed_by_user_id": NO_SUCH_ID}]
)
def test_database_rejection_raises_and_session_stays_usable(session, bad):
    first = record_audit(session, action="Hold", who="System", why="First")
    with pytest.raises(AuditWriteError):
        record_audit(session, action="Hold", who="System", why="Bad", **bad)
    # Only the failed insert was undone: the earlier row is still there and
    # the session accepts new work.
    assert session.get(AuditRecord, first.id) is not None
    second = record_audit(session, action="Hold", who="System", why="Second")
    assert second.id is not None
    assert count_audits(session) == 2


def test_service_never_commits_or_rolls_back(session, monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("record_audit must not commit or roll back")

    monkeypatch.setattr(session, "commit", forbidden)
    monkeypatch.setattr(session, "rollback", forbidden)
    record_audit(session, action="Hold", who="System", why="Payment")
    with pytest.raises(AuditWriteError):
        record_audit(
            session, action="Hold", who="System", why="Bad", payment_id=NO_SUCH_ID
        )