"""Customer registration: a user with the Basic level and an empty wallet.

The wallet starts at 0.00 because it has no ledger entries.
Balances are calculated from the ledger, not stored in the wallet.

The service validates customer data, hashes the password, creates the
customer and wallet inside one SAVEPOINT, and only flushes.
The caller is responsible for committing the transaction.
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
from app.shared.auth.password import hash_password

# Default verification level assigned to new customers.
BASIC_LEVEL = "Basic"

# Default values assigned by the system.
CUSTOMER_ROLE = "Customer"
ACTIVE_STATUS = "Active"

# Maximum lengths based on the database columns.
MAX_FULL_NAME = 100
MAX_PHONE = 20
MAX_EMAIL = 150

# Database unique constraints used to identify duplicate users.
_UNIQUE_USER_CONSTRAINTS = {"uq_users_phone_number", "uq_users_email"}


@dataclass(frozen=True)
class Registration:
    """Contains the newly created user and wallet."""

    user: User
    wallet: Wallet


def _clean(name: str, value: str, max_length: int) -> str:
    """Validate and clean a text field."""

    if not isinstance(value, str):
        raise InvalidUserData(f"{name} must be text")

    value = value.strip()

    if not value:
        raise InvalidUserData(f"{name} must not be blank")

    if len(value) > max_length:
        raise InvalidUserData(
            f"{name} must be at most {max_length} characters"
        )

    return value


def _create_wallet(session: Session, user: User) -> Wallet:
    """Create an empty EGP wallet for the customer."""

    wallet = Wallet(user_id=user.id)

    session.add(wallet)
    session.flush()

    return wallet


def register_customer(
    session: Session,
    *,
    full_name: str,
    phone_number: str,
    email: str,
    password: str,
) -> Registration:
    """Register a customer and create an empty wallet.

    Raises:
        InvalidUserData: If the submitted data is invalid.
        VerificationLevelNotFound: If the Basic level is missing.
        DuplicateUser: If the phone number or email already exists.
    """

    # Validate and clean the customer information.
    full_name = _clean("full_name", full_name, MAX_FULL_NAME)
    phone_number = _clean("phone_number", phone_number, MAX_PHONE)
    email = _clean("email", email, MAX_EMAIL)

    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise InvalidUserData("email is not a valid address")

    # Validate the password before hashing it.
    if not isinstance(password, str) or len(password) < 8:
        raise InvalidUserData("password must be at least 8 characters")

    if len(password) > 128:
        raise InvalidUserData("password must be at most 128 characters")

    # Hash the password before storing it in the database.
    hashed_password = hash_password(password)

    # Find the Basic verification level assigned to new customers.
    level = session.scalars(
        select(VerificationLevel).where(
            VerificationLevel.name == BASIC_LEVEL
        )
    ).first()

    if level is None:
        raise VerificationLevelNotFound(
            f"verification level {BASIC_LEVEL!r} not found; load the seed data"
        )

    # Check whether the phone number is already registered.
    existing_phone = session.scalars(
        select(User.id).where(User.phone_number == phone_number)
    ).first()

    if existing_phone is not None:
        raise DuplicateUser("phone number is already registered")

    # Check whether the email is already registered.
    existing_email = session.scalars(
        select(User.id).where(User.email == email)
    ).first()

    if existing_email is not None:
        raise DuplicateUser("email is already registered")

    # Create the customer with system-controlled fields.
    user = User(
        role=CUSTOMER_ROLE,
        full_name=full_name,
        phone_number=phone_number,
        email=email,
        password_hash=hashed_password,
        status=ACTIVE_STATUS,
        verification_level_id=level.id,
    )

    try:
        # Use one SAVEPOINT so user and wallet creation succeed or fail together.
        with session.begin_nested():
            session.add(user)
            session.flush()

            wallet = _create_wallet(session, user)

    except IntegrityError as exc:
        # Handle duplicate registrations caused by concurrent requests.
        diag = getattr(exc.orig, "diag", None)

        if getattr(diag, "constraint_name", None) in _UNIQUE_USER_CONSTRAINTS:
            raise DuplicateUser(
                "phone number or email is already registered"
            ) from exc

        raise

    # Return both objects without committing the outer transaction.
    return Registration(user=user, wallet=wallet)
