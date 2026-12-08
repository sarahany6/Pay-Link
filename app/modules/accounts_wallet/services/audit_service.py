"""Audit records: who did what, when and why, for every money movement.

Transaction ownership: this service only flushes. It never commits or rolls
back the caller's transaction. The insert runs inside a SAVEPOINT, so if the
database refuses the row, only that insert is undone and the caller's session
stays usable (the caller decides whether to roll back everything).

The ledger service links every ledger row to one audit record
(ledger_entries.audit_record_id is NOT NULL), so a money movement cannot be
written without one.
"""

from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import AuditRecord
from app.modules.accounts_wallet.services.exceptions import (
    AuditRecordError,
    InvalidAuditData,
)

MAX_ACTION = 100  # audit_records.action VARCHAR(100)
MAX_WHO = 100  # audit_records.who VARCHAR(100)
MAX_WHY = 255  # audit_records.why VARCHAR(255)


def _clean(name: str, value: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise InvalidAuditData(f"{name} must be text")
    value = value.strip()
    if not value:
        raise InvalidAuditData(f"{name} must not be blank")
    if len(value) > max_length:
        raise InvalidAuditData(f"{name} must be at most {max_length} characters")
    return value


def record_audit(
    session: Session,
    *,
    action: str,
    who: str,
    why: str,
    performed_by_user_id: int | None = None,
    payment_id: int | None = None,
    occurred_at: datetime | None = None,
) -> AuditRecord:
    """Create one audit record and return it (flushed, so it has an id).

    action: what happened, e.g. "HoldFunds", "TopUp".
    who: the actor as text, e.g. "customer:12" or "system:scheduler".
    why: the reason.
    performed_by_user_id: the acting user; None for system actors.
    payment_id: the payment concerned; None for admin actions.
    occurred_at: timezone-aware time; defaults to now (UTC).

    Raises InvalidAuditData for bad input and AuditRecordError if the
    database refuses the row.
    """
    action = _clean("action", action, MAX_ACTION)
    who = _clean("who", who, MAX_WHO)
    why = _clean("why", why, MAX_WHY)

    if occurred_at is None:
        occurred_at = datetime.now(UTC)
    elif occurred_at.tzinfo is None:
        raise InvalidAuditData("occurred_at must be timezone-aware")

    record = AuditRecord(
        action=action,
        who=who,
        why=why,
        occurred_at=occurred_at,
        performed_by_user_id=performed_by_user_id,
        payment_id=payment_id,
    )
    try:
        with session.begin_nested():
            session.add(record)
            session.flush()
    except SQLAlchemyError as exc:
        raise AuditRecordError("could not store the audit record") from exc
    return record
