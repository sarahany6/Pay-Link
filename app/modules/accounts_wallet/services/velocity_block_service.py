"""Apply an automatic velocity block to a user account.

Fraud Checks decides that an account must be blocked, but the users table
belongs to Accounts and Wallet (ADR-0003), so the write lives here.

Transaction ownership: this function only flushes. It never commits, so the
pay flow can commit the Rejected payment and the block together.
"""

from datetime import datetime

from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import User
from app.modules.accounts_wallet.services.exceptions import WalletModuleError

BLOCKED_STATUS = "Blocked"


class UserNotFound(WalletModuleError):
    """The user to block does not exist."""


def apply_velocity_block(
    session: Session, user_id: int, until: datetime, reason: str
) -> None:
    """Set status Blocked and the velocity fields in one flush.

    The database CHECK block_fields_only_if_blocked refuses the velocity
    fields without status "Blocked", so all three change together. A manual
    (support) block is not touched: it lives in blocked_until/block_reason.
    The block ends through expire_user_blocks, which already understands the
    velocity fields.
    """
    if until.tzinfo is None or until.utcoffset() is None:
        raise ValueError("until must be timezone-aware")
    user = session.get(User, user_id)
    if user is None:
        raise UserNotFound(f"user {user_id} was not found")
    user.status = BLOCKED_STATUS
    user.velocity_blocked_until = until
    user.velocity_block_reason = reason[:255]
    session.flush()
