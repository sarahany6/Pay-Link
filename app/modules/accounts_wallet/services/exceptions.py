"""Errors raised by the Accounts and Wallet services.

Every service error derives from AccountsWalletError, so a caller (route or
orchestrator) can catch one type and still tell the cases apart.
"""


class AccountsWalletError(Exception):
    """Base class of all Accounts and Wallet service errors."""


class AuditValidationError(AccountsWalletError):
    """The audit data is invalid (blank or too long text, naive timestamp)."""


class AuditWriteError(AccountsWalletError):
    """The database rejected the audit record (e.g. unknown user or payment).

    The failed insert is already undone. The caller must treat the whole
    financial operation as failed and roll back its own transaction.
    """