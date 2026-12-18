"""Create funded customers for the load test and print them as JSON.

Run inside the app container (stdout is the data, progress goes to stderr):

    docker compose exec -T app python -m scripts.load.prepare_load_data \
        --users 1500 > tests/load/users.json

Every customer gets a wallet topped up through the real top_up service, so each
test payment has a ledger entry and an audit record. Tokens last 6 hours because
the app has no login endpoint.

--relax-rules is for the shared-wallet scenario only: it raises the daily limit
and the velocity limit so that a few wallets can take thousands of payments and
the test measures wallet locking instead of fraud rejections.
"""

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import jwt
from sqlalchemy import func, select, update

# Importing the modules registers every table, so foreign keys resolve.
import app.modules.accounts_wallet
import app.modules.biller_catalog
import app.modules.fees_commissions
import app.modules.fraud_checks
import app.modules.notifications
import app.modules.payment_processing  # noqa: F401
from app.modules.accounts_wallet import User, VerificationLevel
from app.modules.accounts_wallet.services import account_service
from app.modules.accounts_wallet.services.topup_service import top_up
from app.modules.fraud_checks.models.fraud_rule import FraudRule
from app.shared.auth.password import hash_password
from app.shared.database import SessionLocal

BIG = 100_000_000


def relax_rules(session) -> int:
    """A level with a huge daily limit, and a velocity rule that never trips."""
    level = session.scalar(select(VerificationLevel).where(VerificationLevel.name == "LoadTest"))
    if level is None:
        level = VerificationLevel(name="LoadTest", daily_limit=Decimal("10000000.00"))
        session.add(level)
    session.execute(
        update(FraudRule).where(FraudRule.rule_type == "VelocityLimit").values(max_payments=BIG)
    )
    session.commit()
    return level.id


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=1500)
    parser.add_argument("--balance", default="2000.00")
    parser.add_argument("--prefix", default="load")
    parser.add_argument("--relax-rules", action="store_true")
    args = parser.parse_args()

    secret = os.environ["JWT_SECRET_KEY"]
    expires = datetime.now(UTC) + timedelta(hours=6)
    password_hash = hash_password("load-test-password")  # hashing 1500 times is slow
    account_service.hash_password = lambda _password: password_hash

    users = []
    with SessionLocal() as session:
        level_id = relax_rules(session) if args.relax_rules else None
        # Numbers continue after the existing users, so a second run (for
        # example the shared-wallet one) never repeats a phone number.
        first = session.scalar(select(func.count(User.id))) + 1
        for number in range(first, first + args.users):
            tag = f"{args.prefix}{number:06d}"
            registration = account_service.register_customer(
                session,
                full_name=f"Load User {number}",
                phone_number=f"019{number:08d}",
                email=f"{tag}@load.test",
                password="load-test-password",
            )
            if level_id is not None:
                registration.user.verification_level_id = level_id
            session.commit()
            top_up(
                session,
                wallet_id=registration.wallet.id,
                amount=Decimal(args.balance),
                method="SimulatedCard",
                idempotency_key=f"{tag}-funding",
                who="load test",
                why="fund a load test wallet",
            )
            session.commit()
            users.append(
                {
                    "user_id": registration.user.id,
                    "wallet_id": registration.wallet.id,
                    "token": jwt.encode(
                        {"sub": str(registration.user.id), "exp": expires},
                        secret,
                        algorithm="HS256",
                    ),
                }
            )
            if len(users) % 100 == 0:
                print(f"{len(users)} users ready", file=sys.stderr)
    json.dump({"balance": args.balance, "users": users}, sys.stdout)


if __name__ == "__main__":
    main()
