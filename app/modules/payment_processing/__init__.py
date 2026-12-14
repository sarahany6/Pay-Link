"""Payment Processing module: payments and their state history.

Public interface: the models and the two core operations. The repository,
the state machine and the idempotency helper are internal building blocks.
"""

from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.payment_processing.payment_service import (
    create_payment,
    transition,
)

__all__ = [
    "Payment",
    "PaymentStateChange",
    "create_payment",
    "transition",
]
