"""Shared helpers for the payment API route tests: constants, the fraud-check
spy, a user factory and small database reads. The fixtures that use them are
in conftest.py; the fake biller comes from the pay-flow tests (pay_flow/support.py).
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import func, select

from app.modules.accounts_wallet import User
from app.modules.accounts_wallet.models import LedgerEntry
from app.modules.accounts_wallet.services import get_wallet_balances
from app.modules.payment_processing import Payment
from app.modules.payment_processing.tests.pay_flow.support import METER

D = Decimal
TODAY = date(2026, 12, 16)
TOTAL = "352.50"  # the fake biller's 350.00 + the fixed 2.50 fee, as JSON shows it
KEY = "key-1"
PROCESSING = "Your payment is being processed"
PASSWORD_HASH = "test-password-hash"

# the fields of a payment in a response; the pay route adds "created"
PAYMENT_FIELDS = {
    "reference",
    "state",
    "status_reason",
    "bill_amount",
    "fee",
    "total",
    "biller_reference",
    "agent_id",
    "created_at",
    "message",
}


@dataclass(frozen=True)
class Verdict:
    """Shaped like Member 2's FraudDecision."""

    rejected: bool
    reason: str | None = None
    rule_id: int | None = None


ALLOWED = Verdict(rejected=False)


@dataclass
class SpyFraudCheck:
    """A fraud check that records every request and answers with `verdict`."""

    verdict: Verdict = ALLOWED
    calls: list = field(default_factory=list)

    def __call__(self, session, request):
        self.calls.append(request)
        return self.verdict


def add_user(session, role, level=None):
    """A flushed user of any role with a unique phone, email and terminal id."""
    token = uuid4().hex
    extra = {}
    if role == "Customer":
        extra["verification_level_id"] = level.id
    elif role == "Agent":
        extra["shop_name"] = f"Shop {token[:8]}"
        extra["terminal_id"] = f"TERM-{token[:12]}"
    user = User(
        role=role,
        full_name=f"Test {role}",
        phone_number=f"02{int(token[:8], 16) % 1_000_000_000:09d}",
        email=f"{role.lower()}-{token}@example.com",
        password_hash=PASSWORD_HASH,
        **extra,
    )
    session.add(user)
    session.flush()
    return user


def inquiry_body(service, **extra):
    return {
        "biller_service_id": service.id,
        "customer_inputs": {"meter_number": METER},
        **extra,
    }


def pay_body(service, *, key=KEY, total=TOTAL, **extra):
    return {**inquiry_body(service), "idempotency_key": key, "expected_total": total, **extra}


def payment_count(session):
    return session.scalar(select(func.count()).select_from(Payment))


def charge_count(session, reference):
    return session.scalar(
        select(func.count())
        .select_from(LedgerEntry)
        .join(Payment, Payment.id == LedgerEntry.payment_id)
        .where(Payment.reference == reference, LedgerEntry.entry_type == "Charge")
    )


def balances(session, wallet):
    """(available, held) of the wallet as the database has it now."""
    session.expire_all()  # the route wrote through other sessions
    money = get_wallet_balances(session, wallet.id)
    return money.available, money.held
