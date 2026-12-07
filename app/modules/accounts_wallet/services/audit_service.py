"""Audit records for money movements and admin actions.

Transaction rule: this service only flushes. It never commits and never rolls
back the caller's transaction. The insert runs inside a savepoint, so a
database rejection undoes only the audit row and the session stays usable.

Every ledger row needs an existing audit record (ledger_entries.audit_record_id
is NOT NULL), so the money services call record_audit first and reuse the
returned record's id for all rows of one operation.
"""

from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models.audit_record import AuditRecord
from app.modules.accounts_wallet.services.exceptions import (
    AuditValidationError,
    AuditWriteError,
)

# Column lengths of audit_records.
MAX_ACTION_LENGTH = 100
MAX_WHO_LENGTH = 100
MAX_WHY_LENGTH = 255


def _clean_text(field: str, value: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise AuditValidationError(f"{field} must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise AuditValidationError(f"{field} must not be blank")
    if len(cleaned) > max_length:
        raise AuditValidationError(f"{field} must be at most {max_length} characters")
    return cleaned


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
    """Store one audit record and return it with its id populated.

    performed_by_user_id is None for system actors (scheduler, callbacks,
    retries). payment_id is None for admin actions. occurred_at defaults to
    the current UTC time; a supplied value must be timezone-aware.

    Raises AuditValidationError for invalid input and AuditWriteError when
    the database rejects the row.
    """
    action = _clean_text("action", action, MAX_ACTION_LENGTH)
    who = _clean_text("who", who, MAX_WHO_LENGTH)
    why = _clean_text("why", why, MAX_WHY_LENGTH)

    if occurred_at is None:
        occurred_at = datetime.now(UTC)
    elif occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
        raise AuditValidationError("occurred_at must be timezone-aware")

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
        raise AuditWriteError(f"audit record could not be stored: {exc}") from exc
    return record