"""Helpers for the admin route tests: the reason every write sends and the audit trail."""

from types import SimpleNamespace

from sqlalchemy import text

REASON = "ticket ADM-42"


def audits(session):
    """Every audit record, oldest first, as plain values."""
    rows = session.execute(
        text(
            "SELECT action, who, why, performed_by_user_id, payment_id "
            "FROM audit_records ORDER BY id"
        )
    )
    return [SimpleNamespace(**row._asdict()) for row in rows]


def assert_one_audit(session, admin, action, why=REASON):
    """Exactly one audit record exists and it is this admin's action."""
    records = audits(session)
    assert len(records) == 1, records
    record = records[0]
    assert record.action == action
    assert record.who == f"admin:{admin.id}"
    assert record.why == why
    assert record.performed_by_user_id == admin.id
    assert record.payment_id is None
