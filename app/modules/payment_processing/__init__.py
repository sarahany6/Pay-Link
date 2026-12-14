"""Payment Processing module: payments and their state history.

Public interface: the models, the two core operations (create_payment,
transition) and the two outcomes (complete_payment, fail_payment). The
repository, the state machine and the idempotency helper are internal
building blocks.
"""

from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.payment_processing.payment_outcomes import (
    CompletionResult,
    complete_payment,
    fail_payment,
)
from app.modules.payment_processing.payment_service import (
    create_payment,
    transition,
)

__all__ = [
    "CompletionResult",
    "Payment",
    "PaymentStateChange",
    "complete_payment",
    "create_payment",
    "fail_payment",
    "transition",
]
