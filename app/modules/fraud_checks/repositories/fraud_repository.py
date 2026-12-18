"""Read-only database queries used by the Fraud Checks service."""

from datetime import datetime
from decimal import Decimal

from app.modules.accounts_wallet.models.user import User
from app.modules.fraud_checks.models.fraud_rule import FraudRule
from app.modules.payment_processing.models.payment import Payment
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

# Payment states whose amount already counts against the daily limit.
DAILY_LIMIT_STATES = ("FundsHeld", "SentToBiller", "Unknown", "Completed")


class FraudRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_customer(self, customer_id: int) -> User | None:
        return self._session.scalars(
            select(User)
            .options(selectinload(User.verification_level))
            .where(User.id == customer_id, User.role == "Customer")
        ).first()

    def get_rules(self) -> list[FraudRule]:
        return list(
            self._session.scalars(select(FraudRule)).all()
        )

    def get_paid_today(
        self,
        customer_id: int,
        start: datetime,
        end: datetime,
        exclude_payment_id: int | None = None,
    ) -> Decimal:
        """Sum bill amounts that count against today's daily limit.

        Payments still waiting for the biller (FundsHeld, SentToBiller,
        Unknown) count as well as Completed ones. The payment being checked
        already exists as Initiated, so it is excluded by id.
        """
        statement = select(func.sum(Payment.bill_amount)).where(
            Payment.customer_id == customer_id,
            Payment.state.in_(DAILY_LIMIT_STATES),
            Payment.created_at >= start,
            Payment.created_at < end,
        )
        if exclude_payment_id is not None:
            statement = statement.where(Payment.id != exclude_payment_id)
        total = self._session.scalar(statement)
        return Decimal("0.00") if total is None else total

    def get_recent_payment_times(
        self,
        customer_id: int,
        since: datetime,
        exclude_payment_id: int | None = None,
    ) -> list[datetime]:
        statement = select(Payment.created_at).where(
            Payment.customer_id == customer_id,
            Payment.created_at >= since,
        )
        if exclude_payment_id is not None:
            statement = statement.where(Payment.id != exclude_payment_id)
        statement = statement.order_by(Payment.created_at.asc())
        return list(self._session.scalars(statement).all())
