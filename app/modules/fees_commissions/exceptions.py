"""Errors raised by the Fees and Commissions services.

Callers (the payment flow, routes) translate these; the services only raise them.
"""


class FeesCommissionsError(Exception):
    """Base class of the errors raised by this module's services."""


class FeeRuleNotFound(FeesCommissionsError):
    """No fee rule exists with the given id."""


class InvalidCommission(FeesCommissionsError):
    """An amount, rate or credited_at that the commissions table must not store."""


class CommissionAlreadyRecorded(FeesCommissionsError):
    """The payment already has a commission, or the ledger row is already used by one."""


class InvalidFeeRule(FeesCommissionsError, ValueError):
    """A fee rule edit the fee strategies or the fee_rules table cannot accept."""
