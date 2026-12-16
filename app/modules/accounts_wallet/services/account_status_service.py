"""Expire account block sources in an independent transaction."""

from datetime import UTC, datetime

from sqlalchemy import select

from app.modules.accounts_wallet.models import User
from app.shared.database.session import SessionLocal

ACTIVE_STATUS = "Active"
BLOCKED_STATUS = "Blocked"


def expire_user_blocks(user_id: int, *, now: datetime | None = None) -> bool:
    """Clear expired block sources for a user.

    Returns True when the persisted user row changed. Each source expires
    independently; legacy Blocked rows without source data remain blocked.
    """
    if now is None:
        now = datetime.now(UTC)
    elif not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")

    session = SessionLocal()
    try:
        user = session.scalars(
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)
        ).first()
        if user is None:
            return False

        original_state = (
            user.status,
            user.blocked_until,
            user.block_reason,
            user.velocity_blocked_until,
            user.velocity_block_reason,
        )
        had_identifiable_block = any(original_state[1:])

        if user.blocked_until is not None and user.blocked_until <= now:
            user.blocked_until = None
            user.block_reason = None

        if (
            user.velocity_blocked_until is not None
            and user.velocity_blocked_until <= now
        ):
            user.velocity_blocked_until = None
            user.velocity_block_reason = None

        has_manual_block = (
            user.blocked_until is not None or user.block_reason is not None
        )
        has_velocity_block = (
            user.velocity_blocked_until is not None
            or user.velocity_block_reason is not None
        )

        is_legacy_blocked = (
            original_state[0] == BLOCKED_STATUS and not had_identifiable_block
        )
        if has_manual_block or has_velocity_block or is_legacy_blocked:
            user.status = BLOCKED_STATUS
        else:
            user.status = ACTIVE_STATUS

        changed = original_state != (
            user.status,
            user.blocked_until,
            user.block_reason,
            user.velocity_blocked_until,
            user.velocity_block_reason,
        )
        if changed:
            session.commit()
        return changed
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
