"""Errors raised by Support services.

Routes translate these into HTTP responses; services only raise them.
"""


class SupportModuleError(Exception):
    """Base class of every error raised by this module's services."""


class InvalidSupportEmployee(SupportModuleError):
    """The actor is missing, is not a SupportEmployee, or is not Active."""


class TargetUserNotFound(SupportModuleError):
    """No user exists with the given id."""


class PaymentNotFound(SupportModuleError):
    """No payment exists with the given exact reference."""


class InvalidTargetRole(SupportModuleError):
    """Only Customer and Agent accounts can be blocked or unblocked.

    Admin and SupportEmployee accounts are never managed through this API.
    """


class InvalidBlockData(SupportModuleError, ValueError):
    """The block reason or the blocked_until datetime is invalid."""


class AccountAlreadyBlocked(SupportModuleError):
    """The account is already Blocked, so it cannot be blocked again."""


class AccountNotBlocked(SupportModuleError):
    """The account is not Blocked, so there is nothing to unblock."""
