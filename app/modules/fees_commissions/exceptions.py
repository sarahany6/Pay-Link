"""Errors raised by the Fees and Commissions services.

Callers (the payment flow, routes) translate these; the services only raise them.
"""


class FeesCommissionsError(Exception):
    """Base class of the errors raised by this module's services."""


class FeeRuleNotFound(FeesCommissionsError):
    """No fee rule exists with the given id."""
