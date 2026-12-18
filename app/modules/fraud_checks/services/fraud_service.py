"""Orchestrate the database reads and pure fraud checks for a payment."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from app.modules.accounts_wallet.services import apply_velocity_block
from app.modules.fraud_checks.repositories.fraud_repository import FraudRepository
from app.modules.fraud_checks.rules.checks import (
    FraudDecision,
    PaymentContext,
    run_fraud_checks,
)
from app.modules.payment_processing.pay_flow import PaymentCheckRequest
from sqlalchemy.orm import Session

CAIRO = ZoneInfo("Africa/Cairo")


class CustomerNotFoundError(LookupError):
    """The requested customer does not exist or is not a Customer."""


class CustomerVerificationLevelMissingError(LookupError):
    """The requested customer has no verification level."""


def _effective_blocked_until(customer) -> datetime | None:
    """When the account's block ends, counting support and velocity blocks.

    A support block with a reason but no end date has no end (None). Without
    this, a velocity block (which only fills velocity_blocked_until) would look
    like a block that never expires.
    """
    if customer.blocked_until is None and customer.block_reason is not None:
        return None
    ends = [
        end
        for end in (customer.blocked_until, customer.velocity_blocked_until)
        if end is not None
    ]
    return max(ends) if ends else None


class FraudService:
    def check_payment(
        self, session: Session, request: PaymentCheckRequest
    ) -> FraudDecision:
        if request.now.tzinfo is None or request.now.utcoffset() is None:
            raise ValueError("PaymentCheckRequest.now must be timezone-aware")

        repository = FraudRepository(session)
        customer = repository.get_customer(request.customer_id)
        if customer is None:
            raise CustomerNotFoundError(
                f"customer {request.customer_id} was not found or is not a Customer"
            )
        if customer.verification_level is None:
            raise CustomerVerificationLevelMissingError(
                f"customer {request.customer_id} has no verification level"
            )

        rules = repository.get_rules()
        cairo_now = request.now.astimezone(CAIRO)
        local_start = cairo_now.replace(hour=0, minute=0, second=0, microsecond=0)
        local_end = local_start + timedelta(days=1)
        start = local_start.astimezone(UTC)
        end = local_end.astimezone(UTC)

        paid_today = repository.get_paid_today(
            request.customer_id,
            start,
            end,
            exclude_payment_id=request.payment_id,
        )

        velocity_windows = [
            rule.window_seconds
            for rule in rules
            if rule.is_active
            and rule.rule_type == "VelocityLimit"
            and rule.window_seconds is not None
        ]
        recent_payment_times: list[datetime] = []
        if velocity_windows:
            since = request.now - timedelta(seconds=max(velocity_windows))
            recent_payment_times = repository.get_recent_payment_times(
                request.customer_id,
                since,
                exclude_payment_id=request.payment_id,
            )

        blocked_until = _effective_blocked_until(customer)

        context = PaymentContext(
            amount=request.bill_amount,
            daily_limit=customer.verification_level.daily_limit,
            paid_today=paid_today,
            recent_payment_times=recent_payment_times,
            now=request.now,
            account_status=customer.status,
            blocked_until=blocked_until,
        )
        decision = run_fraud_checks(rules, context)
        if decision.block_until is not None:
            # Save the block in the same session, without committing: the pay
            # flow commits the Rejected payment and the block together.
            apply_velocity_block(
                session,
                request.customer_id,
                decision.block_until,
                decision.reason or "velocity limit exceeded",
            )
        return decision
