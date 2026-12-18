"""The demo users script creates one Admin, one SupportEmployee and one Agent.

Running it a second time changes nothing (same rule as app/shared/seed.py).
"""

from sqlalchemy import select

from app.modules.accounts_wallet import User, Wallet
from app.shared.auth.password import verify_password
from app.shared.seed_users import DEMO_USERS, seed_demo_users


def test_seed_creates_the_three_staff_users_only_once(session):
    first = seed_demo_users(session)
    second = seed_demo_users(session)

    emails = [row["email"] for row in DEMO_USERS]
    assert first == {email: "created" for email in emails}
    assert second == {email: "already exists" for email in emails}

    users = session.scalars(select(User).where(User.email.in_(emails))).all()
    by_role = {user.role: user for user in users}
    assert len(users) == 3
    assert set(by_role) == {"Admin", "SupportEmployee", "Agent"}

    for row in DEMO_USERS:
        user = by_role[row["role"]]
        assert verify_password(row["password"], user.password_hash)
        assert user.status == "Active"
        assert user.verification_level_id is None  # CHECK level_iff_customer

    agent = by_role["Agent"]
    assert agent.shop_name and agent.terminal_id  # CHECK agent_has_shop_and_terminal

    # Only the Agent gets a wallet (settle_funds credits the commission there),
    # and the second run does not add a second one.
    wallets = session.scalars(
        select(Wallet).where(Wallet.user_id.in_([user.id for user in users]))
    ).all()
    assert [wallet.user_id for wallet in wallets] == [agent.id]
