"""Payment Processing module: payments and their state history.

Public interface: the models, the two core operations (create_payment,
transition), the two outcomes (complete_payment, fail_payment), the error a
late or duplicate outcome raises (InvalidTransition), and the read functions
for other modules (get_payments_by_references, list_payments_for_services,
which return frozen PaymentSummary copies). The repository, the state machine
and the idempotency helper are internal building blocks.
"""

from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.payment_processing.payment_outcomes import (
    CompletionResult,
    complete_payment,
    fail_payment,
)
from app.modules.payment_processing.payment_queries import (
    PaymentSummary,
    get_payments_by_references,
    list_payments_for_services,
)
from app.modules.payment_processing.payment_service import (
    create_payment,
    transition,
)
from app.modules.payment_processing.state import InvalidTransition

__all__ = [
    "CompletionResult",
    "InvalidTransition",
    "Payment",
    "PaymentStateChange",
    "PaymentSummary",
    "complete_payment",
    "create_payment",
    "fail_payment",
    "get_payments_by_references",
    "list_payments_for_services",
    "transition",
]
