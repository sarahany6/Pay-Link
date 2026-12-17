"""Payment Processing module: payments and their state history.

Public interface: the models, the two core operations (create_payment,
transition), the two outcomes (complete_payment, fail_payment), the error a
late or duplicate outcome raises (InvalidTransition), and the read functions
for other modules (get_payments_by_references, list_payments_for_services,
which return frozen PaymentSummary copies), and the pay-a-bill flow
(inquire_bill, pay_bill, their frozen data classes and their two errors) with
its callback handler (handle_biller_callback, register_payment_callbacks), the
re-query scheduler's jobs (RequeryPaymentCommand, run_due_requeries,
sweep_stale_sent_to_biller), and outcome_of / notify_safely, which other modules
use to tell the customer about a payment they completed or failed. The
repository, the state machine and the idempotency helper are internal building
blocks. The HTTP routes (routes package, included by app/main.py) use this
module; they are not part of its interface for other modules.
"""

from app.modules.payment_processing.exceptions import (
    BillInquiryUnavailable,
    PaymentRequestInvalid,
)
from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.payment_processing.pay_flow import (
    BillInquiry,
    PaymentCheckRequest,
    PaymentOutcome,
    inquire_bill,
    notify_safely,
    outcome_of,
    pay_bill,
)
from app.modules.payment_processing.payment_callbacks import (
    handle_biller_callback,
    register_payment_callbacks,
)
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
from app.modules.payment_processing.requery import (
    RequeryPaymentCommand,
    run_due_requeries,
    sweep_stale_sent_to_biller,
)
from app.modules.payment_processing.state import InvalidTransition

__all__ = [
    "BillInquiry",
    "BillInquiryUnavailable",
    "CompletionResult",
    "InvalidTransition",
    "Payment",
    "PaymentCheckRequest",
    "PaymentOutcome",
    "PaymentRequestInvalid",
    "PaymentStateChange",
    "PaymentSummary",
    "RequeryPaymentCommand",
    "complete_payment",
    "create_payment",
    "fail_payment",
    "get_payments_by_references",
    "handle_biller_callback",
    "inquire_bill",
    "list_payments_for_services",
    "notify_safely",
    "outcome_of",
    "pay_bill",
    "register_payment_callbacks",
    "run_due_requeries",
    "sweep_stale_sent_to_biller",
    "transition",
]
