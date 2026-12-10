"""Fraud checks as a Chain of Responsibility. Pure logic: no database access.

Each check looks at a PaymentContext. The first check that rejects ends the
chain with a clear reason; a check that passes hands over to the next one.
The numbers come from the active fraud_rules rows (and the customer's
verification-level daily limit), not from this file.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class PaymentContext:
    amount: Decimal
    daily_limit: Decimal  # from the customer's verification level
    paid_today: Decimal  # payment amounts already counted today
    recent_payment_times: Sequence[datetime]  # earlier payments by this account
    now: datetime
    account_status: str = "Active"  # users.status
    blocked_until: datetime | None = None  # users.blocked_until


@dataclass(frozen=True)
class FraudDecision:
    rejected: bool
    reason: str | None = None
    rule_type: str | None = None
    block_until: datetime | None = None  # set when the account must be blocked


ALLOWED = FraudDecision(rejected=False)


class FraudRuleLike(Protocol):
    """The fraud_rules columns the chain needs (a FraudRule model row works)."""

    rule_type: str
    is_active: bool
    max_payments: int | None
    window_seconds: int | None
    block_minutes: int | None
    min_amount: Decimal | None
    max_amount: Decimal | None


def _egp(value: Decimal) -> str:
    text = f"{value:,.2f}"
    return text[:-3] if text.endswith(".00") else text


class FraudCheck(ABC):
    rule_type: str

    def __init__(self) -> None:
        self._next: FraudCheck | None = None

    def set_next(self, handler: "FraudCheck") -> "FraudCheck":
        self._next = handler
        return handler

    def handle(self, context: PaymentContext) -> FraudDecision:
        decision = self._evaluate(context)
        if decision is not None:
            return decision
        if self._next is not None:
            return self._next.handle(context)
        return ALLOWED

    @abstractmethod
    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        """Return a rejection, or None when this check passes."""


class BlockedAccountCheck(FraudCheck):
    rule_type = "BlockedAccount"

    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        if context.account_status != "Blocked":
            return None
        expired = context.blocked_until is not None and (
            context.blocked_until <= context.now
        )
        if expired:
            return None
        return FraudDecision(True, "account is blocked", self.rule_type)


class SingleAmountCheck(FraudCheck):
    rule_type = "SingleAmountLimit"

    def __init__(self, min_amount: Decimal, max_amount: Decimal) -> None:
        super().__init__()
        self._min = min_amount
        self._max = max_amount

    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        if context.amount < self._min:
            reason = f"amount is below the {_egp(self._min)} EGP minimum"
            return FraudDecision(True, reason, self.rule_type)
        if context.amount > self._max:
            reason = f"amount is above the {_egp(self._max)} EGP maximum"
            return FraudDecision(True, reason, self.rule_type)
        return None


class DailyLimitCheck(FraudCheck):
    rule_type = "DailyLimit"

    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        if context.paid_today + context.amount > context.daily_limit:
            return FraudDecision(True, "daily limit exceeded", self.rule_type)
        return None


class VelocityCheck(FraudCheck):
    """Reject when max_payments were already made within the window, and block."""

    rule_type = "VelocityLimit"

    def __init__(
        self, max_payments: int, window_seconds: int, block_minutes: int
    ) -> None:
        super().__init__()
        self._max_payments = max_payments
        self._window = timedelta(seconds=window_seconds)
        self._block = timedelta(minutes=block_minutes)
        self._block_minutes = block_minutes

    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        window_start = context.now - self._window
        recent = sum(1 for t in context.recent_payment_times if t > window_start)
        if recent < self._max_payments:
            return None
        reason = f"too many payments: account blocked for {self._block_minutes} minutes"
        return FraudDecision(
            True, reason, self.rule_type, block_until=context.now + self._block
        )


# Order of the chain
CHAIN_ORDER = ("BlockedAccount", "SingleAmountLimit", "DailyLimit", "VelocityLimit")


def _build_check(rule: FraudRuleLike) -> FraudCheck:
    if rule.rule_type == "BlockedAccount":
        return BlockedAccountCheck()
    if rule.rule_type == "DailyLimit":
        return DailyLimitCheck()
    if rule.rule_type == "SingleAmountLimit":
        if rule.min_amount is None or rule.max_amount is None:
            raise ValueError("SingleAmountLimit needs min_amount and max_amount")
        return SingleAmountCheck(rule.min_amount, rule.max_amount)
    if rule.rule_type == "VelocityLimit":
        if (
            rule.max_payments is None
            or rule.window_seconds is None
            or rule.block_minutes is None
        ):
            raise ValueError("VelocityLimit needs max_payments, window and block")
        return VelocityCheck(rule.max_payments, rule.window_seconds, rule.block_minutes)
    raise ValueError(f"unknown fraud rule type: {rule.rule_type}")


def build_chain(rules: Iterable[FraudRuleLike]) -> FraudCheck | None:
    """Link the active rules in CHAIN_ORDER; None when no rule is active."""
    active = [r for r in rules if r.is_active]
    checks = [_build_check(r) for r in active]  # raises for unknown types
    checks.sort(key=lambda check: CHAIN_ORDER.index(check.rule_type))
    for current, following in zip(checks, checks[1:], strict=False):
        current.set_next(following)
    return checks[0] if checks else None


def run_fraud_checks(
    rules: Iterable[FraudRuleLike], context: PaymentContext
) -> FraudDecision:
    chain = build_chain(rules)
    return ALLOWED if chain is None else chain.handle(context)
