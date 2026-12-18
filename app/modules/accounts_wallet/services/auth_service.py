"""Authentication operations for Accounts and Wallet users."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import User
from app.modules.accounts_wallet.services.account_status_service import (
    expire_user_blocks,
)
from app.modules.accounts_wallet.services.exceptions import (
    AuthAccountBlocked,
    InvalidCredentials,
)
from app.shared.auth.password import password_hash, verify_password

ACTIVE_STATUS = "Active"
DUMMY_PASSWORD_HASH = password_hash.hash("not-a-real-password")


def authenticate_user(db: Session, username: str, password: str) -> User:
    """Authenticate a user by phone number or email."""
    user = db.scalar(
        select(User).where(
            or_(User.phone_number == username, User.email == username)
        )
    )

    if user is None:
        verify_password(password, DUMMY_PASSWORD_HASH)
        raise InvalidCredentials("invalid username or password")

    if not verify_password(password, user.password_hash):
        verify_password(password, DUMMY_PASSWORD_HASH)
        raise InvalidCredentials("invalid username or password")

    expire_user_blocks(user.id)
    db.refresh(user)
    if user.status != ACTIVE_STATUS:
        raise AuthAccountBlocked("User account is blocked")

    return user
