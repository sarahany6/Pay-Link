"""Load the reference data (levels, fee rules, billers, services, fraud rules).

Safe to run more than once: a row that already exists is left as it is, so
values an admin edited later (FR-24) are never overwritten.

Run with:  python -m app.shared.seed
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import seed_data
from app.modules.accounts_wallet import SystemAccount, VerificationLevel
from app.modules.biller_catalog import Biller, BillerService
from app.modules.fees_commissions import FeeRule
from app.modules.fraud_checks import FraudRule
from app.shared.database import SessionLocal


def _get_or_create[T](
    session: Session,
    model: type[T],
    lookup: dict[str, Any],
    values: dict[str, Any] | None = None,
) -> T:
    instance = session.scalars(select(model).filter_by(**lookup)).first()
    if instance is None:
        instance = model(**lookup, **(values or {}))
        session.add(instance)
        session.flush()
    return instance


def seed_reference_data(session: Session) -> None:
    for row in seed_data.VERIFICATION_LEVELS:
        _get_or_create(
            session,
            VerificationLevel,
            {"name": row["name"]},
            {"daily_limit": row["daily_limit"]},
        )

    fee_rules = {}
    for row in seed_data.FEE_RULES:
        values = {k: v for k, v in row.items() if k != "name"}
        fee_rules[row["name"]] = _get_or_create(
            session, FeeRule, {"name": row["name"]}, values
        )

    billers = {}
    for row in seed_data.BILLERS:
        billers[row["name"]] = _get_or_create(
            session,
            Biller,
            {"name": row["name"]},
            {"integration_key": row["integration_key"]},
        )

    for row in seed_data.BILLER_SERVICES:
        _get_or_create(
            session,
            BillerService,
            {"biller_id": billers[row["biller"]].id, "name": row["name"]},
            {
                "fee_rule_id": fee_rules[row["fee_rule"]].id,
                "min_amount": row["min_amount"],
                "max_amount": row["max_amount"],
                "required_fields": row["required_fields"],
            },
        )

    for row in seed_data.FRAUD_RULES:
        values = {k: v for k, v in row.items() if k != "rule_type"}
        _get_or_create(session, FraudRule, {"rule_type": row["rule_type"]}, values)

    for row in seed_data.SYSTEM_ACCOUNTS:
        _get_or_create(session, SystemAccount, {"name": row["name"]})

    session.commit()


def main() -> None:
    with SessionLocal() as session:
        seed_reference_data(session)


if __name__ == "__main__":
    main()
