"""Errors raised by the Payment Processing services.

Callers (routes, workers) translate these; the services only raise them.
InvalidTransition (state/base.py) and DuplicateKey (idempotency.py) already
exist and stay where they are.
"""


class PaymentProcessingError(Exception):
    """Base class of the errors raised by this module's services."""


class PaymentNotFound(PaymentProcessingError):
    """No payment exists with the given id."""


class InvalidPaymentAmount(PaymentProcessingError, ValueError):
    """A money value is not a finite Decimal (money is never a float)."""


class InvalidStatusFields(PaymentProcessingError, ValueError):
    """A status field does not fit the move.

    rejected_by_fraud_rule_id is only allowed on a move to Rejected (the
    database CHECK allows it only then), status_reason only on a move to
    Rejected or Failed, and a status reason must not be blank or longer than
    the 255-character column.
    """
