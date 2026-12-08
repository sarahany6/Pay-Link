"""Customer registration: a user with the Basic level and an empty wallet.

The wallet starts at 0.00 because it has no ledger entries (balances are
SUM over the ledger; there is no balance column).

Transaction ownership: this service only flushes. The user and the wallet are
created inside one SAVEPOINT, so if either fails nothing of the registration
stays in the caller's transaction (no user without a wallet). The caller
commits.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import User, VerificationLevel, Wallet
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateUser,
    InvalidUserData,
    VerificationLevelNotFound,
)

BASIC_LEVEL = "Basic"  # verification_levels.name, loaded by the seed data
CUSTOMER_ROLE = "Customer"
ACTIVE_STATUS = "Active"

MAX_FULL_NAME = 100  # users.full_name VARCHAR(100)
MAX_PHONE = 20  # users.phone_number VARCHAR(20)
MAX_EMAIL = 150  # users.email VARCHAR(150)

_UNIQUE_USER_CONSTRAINTS = {"uq_users_phone_number", "uq_users_email"}


@dataclass(frozen=True)
class Registration:
    user: User
    wallet: Wallet


def _clean(name: str, value: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise InvalidUserData(f"{name} must be text")
    value = value.strip()
    if not value:
        raise InvalidUserData(f"{name} must not be blank")
    if len(value) > max_length:
        raise InvalidUserData(f"{name} must be at most {max_length} characters")
    return value


def _create_wallet(session: Session, user: User) -> Wallet:
    wallet = Wallet(user_id=user.id)  # currency defaults to EGP
    session.add(wallet)
    session.flush()
    return wallet


def register_customer(
    session: Session, *, full_name: str, phone_number: str, email: str
) -> Registration:
    """Register a customer: role Customer, status Active, Basic level, wallet.

    Raises InvalidUserData for bad input, VerificationLevelNotFound if the
    Basic level is not seeded, and DuplicateUser if the phone number or email
    is already registered.
    """
    full_name = _clean("full_name", full_name, MAX_FULL_NAME)
    phone_number = _clean("phone_number", phone_number, MAX_PHONE)
    email = _clean("email", email, MAX_EMAIL)
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise InvalidUserData("email is not a valid address")

    level = session.scalars(
        select(VerificationLevel).where(VerificationLevel.name == BASIC_LEVEL)
    ).first()
    if level is None:
        raise VerificationLevelNotFound(
            f"verification level {BASIC_LEVEL!r} not found; load the seed data"
        )

    if session.scalars(
        select(User.id).where(User.phone_number == phone_number)
    ).first():
        raise DuplicateUser("phone number is already registered")
    if session.scalars(select(User.id).where(User.email == email)).first():
        raise DuplicateUser("email is already registered")

    user = User(
        role=CUSTOMER_ROLE,
        full_name=full_name,
        phone_number=phone_number,
        email=email,
        status=ACTIVE_STATUS,
        verification_level_id=level.id,
    )
    try:
        with session.begin_nested():
            session.add(user)
            session.flush()
            wallet = _create_wallet(session, user)
    except IntegrityError as exc:
        # two registrations racing past the checks above: the unique
        # constraints still protect the data
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) in _UNIQUE_USER_CONSTRAINTS:
            raise DuplicateUser("phone number or email is already registered") from exc
        raise
    return Registration(user=user, wallet=wallet)




