"""Read-only Support payment lookup and state-history retrieval."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models.user import User
from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.support.services.exceptions import (
    InvalidSupportEmployee,
    PaymentNotFound,
)

SUPPORT_ROLE = "SupportEmployee"
ACTIVE_STATUS = "Active"


def _require_support_employee(session: Session, actor: User | None) -> None:
    """Recheck the Support actor against the current database state."""
    if not isinstance(actor, User) or actor.id is None:
        raise InvalidSupportEmployee(
            "an authenticated support employee is required"
        )

    current = session.get(User, actor.id, populate_existing=True)
    if (
        current is None
        or current.role != SUPPORT_ROLE
        or current.status != ACTIVE_STATUS
    ):
        raise InvalidSupportEmployee(
            "only an active SupportEmployee can search payments"
        )


def get_payment_by_reference(
    session: Session,
    *,
    actor: User,
    reference: str,
) -> tuple[Payment, list[PaymentStateChange]]:
    """Return a payment and all of its history in chronological order.

    The operation is read-only. PaymentNotFound is raised when the exact
    reference does not identify a payment.
    """
    _require_support_employee(session, actor)

    payment = session.scalars(
        select(Payment).where(Payment.reference == reference)
    ).first()
    if payment is None:
        raise PaymentNotFound(f"payment with reference {reference!r} not found")

    history = list(
        session.scalars(
            select(PaymentStateChange)
            .where(PaymentStateChange.payment_id == payment.id)
            .order_by(
                PaymentStateChange.changed_at,
                PaymentStateChange.id,
            )
        ).all()
    )
    return payment, history
