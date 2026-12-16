"""Shared test helpers for the pay-a-bill flow tests: constants, the fake biller
adapter, the setup functions and two helpers for the concurrency tests
(run_together, lowest_available_balance). The fixtures are in conftest.py.

FakeBiller can be set to success, refuse, timeout or pending (TopUpNet). A
timeout is what the real adapters return after their 10-second limit:
BillerOutcome.UNKNOWN. The fake records every call and, during pay(), the
payment's state and held amount as they are in the database at that moment.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.accounts_wallet.models import LedgerEntry, Wallet
from app.modules.accounts_wallet.services import get_held_for_payment, top_up
from app.modules.biller_catalog import Biller, BillerService
from app.modules.biller_integration import (
    BillerAdapter,
    BillerOutcome,
    BillerResult,
    BillerUnavailableError,
)
from app.modules.fees_commissions import FeeRule
from app.modules.payment_processing import Payment

D = Decimal
START_BALANCE = D("500.00")
BILL = D("350.00")  # US-8: 350.00 + 2.50 fee = 352.50
METER = "MTR-1001"
BILLER_REFERENCE = "EC-778899"
REFUSAL_REASON = "The payment amount is higher than the bill"  # AquaCo's AQ-07 text
TIMEOUT_REASON = "The biller did not respond in time"
PENDING_REASON = "Accepted, the final result will follow"  # TopUpNet's answer


@dataclass
class FakeBiller(BillerAdapter):
    """A BillerAdapter whose answers the test chooses."""

    factory: sessionmaker
    mode: str = "success"  # success | refuse | timeout | pending
    bill_amount: Decimal = BILL
    unreachable: bool = False
    inquiries: list = field(default_factory=list)
    payments: list = field(default_factory=list)
    seen_during_pay: list = field(default_factory=list)  # (state, held) per pay()

    def inquire(self, account_number):
        self.inquiries.append(account_number)
        if self.unreachable:
            raise BillerUnavailableError("connection refused")
        return self.bill_amount

    def pay(self, payment_reference, account_number, amount):
        self.payments.append((payment_reference, account_number, amount))
        with self.factory() as s:  # what the database says while the biller works
            payment = s.scalars(
                select(Payment).where(Payment.reference == payment_reference)
            ).one()
            wallet_id = s.scalar(
                select(Wallet.id).where(Wallet.user_id == payment.customer_id)
            )
            held = get_held_for_payment(s, wallet_id, payment.id)
            self.seen_during_pay.append((payment.state, held))
        if self.mode == "success":
            return BillerResult(BillerOutcome.SUCCESS, biller_reference=BILLER_REFERENCE)
        if self.mode == "refuse":
            return BillerResult(BillerOutcome.FAILED, error_code="AQ-07", reason=REFUSAL_REASON)
        if self.mode == "timeout":
            return BillerResult(BillerOutcome.UNKNOWN, reason=TIMEOUT_REASON)
        if self.mode == "pending":
            return BillerResult(BillerOutcome.PENDING, reason=PENDING_REASON)
        raise AssertionError(f"unknown fake mode {self.mode!r}")

    def query_status(self, payment_reference):
        raise AssertionError("the pay flow must not re-query; that is the scheduler's job")


def add_wallet(session, user, amount):
    wallet = Wallet(user_id=user.id)
    session.add(wallet)
    session.flush()
    if amount > 0:
        top_up(
            session,
            wallet_id=wallet.id,
            amount=amount,
            method="SimulatedCard",
            idempotency_key=f"setup-top-up-{user.id}",
            who="system:test",
            why="test setup",
        )
    return wallet


def add_service(
    session,
    *,
    biller_name="ElectroCo",
    integration_key="electroco",
    required_fields=("meter_number",),
    min_amount=D("5.00"),
    max_amount=D("10000.00"),
):
    fee_rule = FeeRule(name=f"Fixed 2.50 {biller_name}", fee_type="Fixed", fixed_amount=D("2.50"))
    biller = Biller(name=biller_name, integration_key=integration_key)
    session.add_all([fee_rule, biller])
    session.flush()
    service = BillerService(
        biller_id=biller.id,
        fee_rule_id=fee_rule.id,
        name="Electricity bill",
        min_amount=min_amount,
        max_amount=max_amount,
        required_fields=list(required_fields),
    )
    session.add(service)
    session.flush()
    return service


def run_together(jobs):
    """Run every job in its own thread; return their results in job order."""
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = [pool.submit(job) for job in jobs]
        return [future.result(timeout=60) for future in futures]


def lowest_available_balance(engine, wallet_id):
    """The lowest Available balance the wallet ever had: the smallest running
    total of its Available ledger rows, in the order they were written."""
    with Session(engine) as s:
        amounts = s.scalars(
            select(LedgerEntry.amount)
            .where(LedgerEntry.wallet_id == wallet_id, LedgerEntry.bucket == "Available")
            .order_by(LedgerEntry.id)
        ).all()
    running, lowest = D("0.00"), D("0.00")
    for amount in amounts:
        running += amount
        lowest = min(lowest, running)
    return lowest
