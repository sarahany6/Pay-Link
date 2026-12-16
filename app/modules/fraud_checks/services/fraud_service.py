"""Orchestrate the database reads and pure fraud checks for a payment."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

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

        paid_today = repository.get_paid_today(request.customer_id, start, end)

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

        context = PaymentContext(
            amount=request.bill_amount,
            daily_limit=customer.verification_level.daily_limit,
            paid_today=paid_today,
            recent_payment_times=recent_payment_times,
            now=request.now,
            account_status=customer.status,
            blocked_until=customer.blocked_until,
        )
        return run_fraud_checks(rules, context)
    