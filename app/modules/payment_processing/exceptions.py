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
