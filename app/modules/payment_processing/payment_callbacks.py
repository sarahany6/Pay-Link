"""The biller's final answer by callback (TopUpNet), at service level.

pay_bill leaves a TopUpNet payment in SentToBiller (PENDING): TopUpNet has
accepted it and will call back with the result. Biller Integration checks the
callback's signature, parses it and calls the handler that Payment Processing
registered with register_callback_handler; this module is that handler.

The first event wins. A duplicate or late callback (hard case 6), a callback
with no final status and one for a reference PayLink does not have are
ignored and logged: the handler writes nothing and raises nothing, so the
callback route still answers 200 and TopUpNet stops resending.
"""

import logging
from collections.abc import Callable
from functools import partial

from sqlalchemy.orm import Session

from app.modules.biller_catalog import get_service_for_payment
from app.modules.biller_integration import (
    BillerOutcome,
    BillerResult,
    register_callback_handler,
)
from app.modules.payment_processing.pay_flow import (
    OnOutcome,
    PaymentOutcome,
    apply_biller_answer,
    notify_nobody,
    notify_safely,
    outcome_of,
)
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.state import InvalidTransition

logger = logging.getLogger(__name__)

FINAL_OUTCOMES = (BillerOutcome.SUCCESS, BillerOutcome.FAILED)


def handle_biller_callback(
    session_factory: Callable[[], Session],
    reference: str,
    result: BillerResult,
    *,
    on_outcome: OnOutcome = notify_nobody,
) -> PaymentOutcome | None:
    """Complete or fail the payment with this reference; commit; notify.

    Returns the payment's new outcome, or None when the callback was ignored
    (no final status, unknown reference, or the payment was already moved by
    another event). on_outcome is called only when the payment changed.
    """
    if result.outcome not in FINAL_OUTCOMES:
        logger.warning(
            "callback for payment %s has no final status (%s); ignored",
            reference,
            result.reason,
        )
        return None

    with session_factory() as session:
        payment = PaymentRepository(session).get_by_reference(reference)
        if payment is None:
            logger.warning("callback for unknown payment %s; ignored", reference)
            return None
        service = get_service_for_payment(session, payment.biller_service_id)
        trigger_source = f"biller:{service.integration_key}:callback"
        try:
            payment = apply_biller_answer(session, payment.id, result, trigger_source)
        except InvalidTransition:
            session.rollback()
            logger.warning(
                "duplicate or late %s callback for payment %s; ignored",
                result.outcome.value,
                reference,
            )
            return None
        session.commit()
        outcome = outcome_of(payment)

    notify_safely(on_outcome, outcome)
    return outcome


def register_payment_callbacks(
    *, session_factory: Callable[[], Session], on_outcome: OnOutcome = notify_nobody
) -> None:
    """Register handle_biller_callback with Biller Integration (once, at startup).

    Biller Integration calls handler(reference, result); the session factory
    and on_outcome are fixed here.
    """
    register_callback_handler(
        partial(handle_biller_callback, session_factory, on_outcome=on_outcome)
    )
