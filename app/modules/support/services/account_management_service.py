"""Support account management: block and unblock Customer and Agent accounts.

Only an active SupportEmployee may do this, and only for Customer and Agent
accounts. Admin and SupportEmployee accounts are never blocked or unblocked
through this service.

The service changes Support block fields independently from Velocity block
fields. The database check requires an Active user to have no block data from
either source.

Checks run in this order, so the first problem found is the one reported:
1. the actor (InvalidSupportEmployee);
2. the block data, block_account only (InvalidBlockData);
3. the target user (TargetUserNotFound, then InvalidTargetRole);
4. the target's current status (AccountAlreadyBlocked / AccountNotBlocked).

Every block and unblock also writes one audit record (record_audit) in the
same transaction, so the change and its audit record are committed together.

Transaction ownership: these functions only flush; the caller commits. The
target row is locked (SELECT ... FOR UPDATE) so two support employees acting
on the same account at the same time run one after the other.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import User
from app.modules.accounts_wallet.services.account_status_service import (
    expire_user_blocks,
)
from app.modules.accounts_wallet.services.audit_service import MAX_WHY, record_audit
from app.modules.support.services.exceptions import (
    AccountAlreadyBlocked,
    AccountNotBlocked,
    InvalidBlockData,
    InvalidSupportEmployee,
    InvalidTargetRole,
    TargetUserNotFound,
)

SUPPORT_ROLE = "SupportEmployee"
CUSTOMER_ROLE = "Customer"
AGENT_ROLE = "Agent"
ACTIVE_STATUS = "Active"
BLOCKED_STATUS = "Blocked"

# The only roles Support may block or unblock.
MANAGEABLE_ROLES = frozenset({CUSTOMER_ROLE, AGENT_ROLE})

BLOCK_ACTION = "BlockAccount"
UNBLOCK_ACTION = "UnblockAccount"

MAX_REASON = 255  # users.block_reason VARCHAR(255)
MAX_ID = 2**63 - 1  # users.id BIGINT


def _require_support_employee(session: Session, actor: User | None) -> None:
    """Check that the actor is an active SupportEmployee.

    The actor is read again from the database so a stale object cannot be
    used after the employee was blocked or changed.
    """
    if not isinstance(actor, User) or actor.id is None:
        raise InvalidSupportEmployee("an authenticated support employee is required")

    current = session.get(User, actor.id, populate_existing=True)
    if (
        current is None
        or current.role != SUPPORT_ROLE
        or current.status != ACTIVE_STATUS
    ):
        raise InvalidSupportEmployee(
            "only an active SupportEmployee can block or unblock accounts"
        )


def _clean_reason(reason: str) -> str:
    """Return the stripped reason, or raise InvalidBlockData."""
    if not isinstance(reason, str):
        raise InvalidBlockData("reason must be text")
    reason = reason.strip()
    if not reason:
        raise InvalidBlockData("reason must not be blank")
    if len(reason) > MAX_REASON:
        raise InvalidBlockData(f"reason must be at most {MAX_REASON} characters")
    return reason


def _check_blocked_until(
    blocked_until: datetime, now: datetime | None
) -> datetime:
    """Check that blocked_until is a timezone-aware datetime in the future."""
    if not isinstance(blocked_until, datetime):
        raise InvalidBlockData("blocked_until must be a datetime")
    if blocked_until.utcoffset() is None:
        raise InvalidBlockData("blocked_until must be timezone-aware")

    if now is None:
        now = datetime.now(UTC)
    elif now.utcoffset() is None:
        raise InvalidBlockData("now must be timezone-aware")

    if blocked_until <= now:
        raise InvalidBlockData("blocked_until must be in the future")
    return blocked_until


def _load_target(
    session: Session, target_user_id: int, *, for_update: bool
) -> User:
    """Load the target user; optionally lock it for a Support state change."""
    if (
        not isinstance(target_user_id, int)
        or isinstance(target_user_id, bool)
        or not 0 < target_user_id <= MAX_ID
    ):
        raise TargetUserNotFound(f"user {target_user_id!r} not found")

    statement = select(User).where(User.id == target_user_id)
    if for_update:
        statement = statement.with_for_update()
    target = session.scalars(
        statement.execution_options(populate_existing=True)
    ).first()
    if target is None:
        raise TargetUserNotFound(f"user {target_user_id} not found")

    if target.role not in MANAGEABLE_ROLES:
        raise InvalidTargetRole(
            f"user {target_user_id} is a {target.role}; only Customer and "
            "Agent accounts can be blocked or unblocked through the Support API"
        )
    return target


def _lock_target(session: Session, target_user_id: int) -> User:
    """Load and lock the target user; it must be a Customer or an Agent."""
    return _load_target(session, target_user_id, for_update=True)


def _audit(
    session: Session, *, action: str, actor: User, target_user_id: int, reason: str
) -> None:
    """Write the audit record: action, who = the support user, why = the reason.

    The target id is put in front of the reason so the record says which
    account was changed. The text is cut to the audit_records.why size.
    """
    record_audit(
        session,
        action=action,
        who=f"support:{actor.id}",
        why=f"user {target_user_id}: {reason}"[:MAX_WHY],
        performed_by_user_id=actor.id,
    )


def _expire_target_before_lock(
    session: Session,
    target_user_id: int,
    *,
    now: datetime | None = None,
) -> None:
    """Validate the target, then expire blocks before taking its row lock."""
    _load_target(session, target_user_id, for_update=False)
    expire_user_blocks(target_user_id, now=now)


def block_account(
    session: Session,
    *,
    actor: User,
    target_user_id: int,
    reason: str,
    blocked_until: datetime,
    now: datetime | None = None,
) -> User:
    """Block a Customer or Agent account and return the updated user.

    Sets status="Blocked", blocked_until and block_reason (the reason is
    stored without leading or trailing spaces). `now` is only for callers
    that need a fixed clock (tests); it defaults to the current UTC time.

    Raises InvalidSupportEmployee, InvalidBlockData, TargetUserNotFound,
    InvalidTargetRole and AccountAlreadyBlocked.
    """
    _require_support_employee(session, actor)
    reason = _clean_reason(reason)
    blocked_until = _check_blocked_until(blocked_until, now)

    _expire_target_before_lock(session, target_user_id, now=now)
    target = _lock_target(session, target_user_id)
    has_support_block = (
        target.blocked_until is not None or target.block_reason is not None
    )
    has_velocity_block = (
        target.velocity_blocked_until is not None
        or target.velocity_block_reason is not None
    )
    is_legacy_blocked = (
        target.status == BLOCKED_STATUS
        and not has_support_block
        and not has_velocity_block
    )
    if has_support_block or is_legacy_blocked:
        raise AccountAlreadyBlocked(f"user {target_user_id} is already blocked")

    target.status = BLOCKED_STATUS
    target.blocked_until = blocked_until
    target.block_reason = reason
    session.flush()
    _audit(
        session,
        action=BLOCK_ACTION,
        actor=actor,
        target_user_id=target_user_id,
        reason=reason,
    )
    return target


def unblock_account(
    session: Session,
    *,
    actor: User,
    target_user_id: int,
) -> User:
    """Unblock a Customer or Agent account and return the updated user.

    Clears the Support fields and leaves the account Blocked while a Velocity
    block remains active. A user with no Support block is not activated.

    Raises InvalidSupportEmployee, TargetUserNotFound, InvalidTargetRole and
    AccountNotBlocked.
    """
    _require_support_employee(session, actor)

    _expire_target_before_lock(session, target_user_id)
    target = _lock_target(session, target_user_id)
    if target.status != BLOCKED_STATUS:
        raise AccountNotBlocked(f"user {target_user_id} is not blocked")

    has_support_block = (
        target.blocked_until is not None or target.block_reason is not None
    )
    if not has_support_block:
        raise AccountNotBlocked(f"user {target_user_id} has no Support block")

    # unblock_account has no reason argument, so the audit reason is the block
    # reason that is being cleared.
    cleared_reason = target.block_reason or "support block removed"
    target.blocked_until = None
    target.block_reason = None
    has_velocity_block = (
        target.velocity_blocked_until is not None
        or target.velocity_block_reason is not None
    )
    target.status = BLOCKED_STATUS if has_velocity_block else ACTIVE_STATUS
    session.flush()
    _audit(
        session,
        action=UNBLOCK_ACTION,
        actor=actor,
        target_user_id=target_user_id,
        reason=f"unblocked, block reason was: {cleared_reason}",
    )
    return target
