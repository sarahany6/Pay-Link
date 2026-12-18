"""Create the demo staff users: one Admin, one SupportEmployee and one Agent.

Only customers can register through the API (POST /accounts/register), so
the admin, support and agent routes need these users. DEV ONLY: the
passwords below are public and must never be used in production.

Safe to run more than once, like app/shared/seed.py: a user whose email or
phone number already exists is left as it is.

Run with:  python -m app.shared.seed_users
In Docker: docker compose exec app python -m app.shared.seed_users
"""

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import User, Wallet
from app.shared.auth.password import hash_password
from app.shared.database import SessionLocal

# DEV ONLY logins (they are also listed in the README).
# The users CHECKs decide the fields: only an Agent has shop_name and
# terminal_id, and only a Customer has verification_level_id (so none here).
DEMO_USERS: list[dict[str, Any]] = [
    {
        "role": "Admin",
        "full_name": "Demo Admin",
        "email": "admin@paylink.example",
        "phone_number": "01000000001",
        "password": "Admin@Demo123",
    },
    {
        "role": "SupportEmployee",
        "full_name": "Demo Support",
        "email": "support@paylink.example",
        "phone_number": "01000000002",
        "password": "Support@Demo123",
    },
    {
        "role": "Agent",
        "full_name": "Demo Agent",
        "email": "agent@paylink.example",
        "phone_number": "01000000003",
        "password": "Agent@Demo123",
        "shop_name": "PayLink Demo Shop",
        "terminal_id": "TERM-DEMO-001",
    },
]


def _find_user(session: Session, row: dict[str, Any]) -> User | None:
    """Email and phone_number are both UNIQUE, so check both."""
    return session.scalars(
        select(User).where(
            or_(User.email == row["email"], User.phone_number == row["phone_number"])
        )
    ).first()


def _ensure_agent_wallet(session: Session, user: User) -> None:
    """Give the Agent a wallet if it has none.

    settle_funds credits the commission to the agent's wallet and raises
    WalletNotFound without one. This is the same row that the private
    _create_wallet in account_service.py makes (Member 2's module, not changed).
    """
    wallet = session.scalars(select(Wallet).where(Wallet.user_id == user.id)).first()
    if wallet is None:
        session.add(Wallet(user_id=user.id))
        session.flush()


def seed_demo_users(session: Session) -> dict[str, str]:
    """Create the demo users that are missing, then commit once.

    Returns {email: "created" or "already exists"}.
    """
    result: dict[str, str] = {}
    for row in DEMO_USERS:
        user = _find_user(session, row)
        if user is None:
            values = {k: v for k, v in row.items() if k != "password"}
            user = User(**values, password_hash=hash_password(row["password"]))
            session.add(user)
            session.flush()
            result[row["email"]] = "created"
        else:
            result[row["email"]] = "already exists"

        if user.role == "Agent":
            _ensure_agent_wallet(session, user)

    session.commit()
    return result


def main() -> None:
    with SessionLocal() as session:
        result = seed_demo_users(session)
    for row in DEMO_USERS:
        print(
            f"{row['role']:<16} {row['email']:<26} {row['password']:<16} "
            f"{result[row['email']]}"
        )


if __name__ == "__main__":
    main()
