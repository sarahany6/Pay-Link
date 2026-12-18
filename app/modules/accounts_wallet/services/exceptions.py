"""Errors raised by the Accounts and Wallet services.

Routes translate these into HTTP responses; services only raise them.
"""


class WalletModuleError(Exception):
    """Base class of every error raised by this module's services."""


class InvalidCredentials(WalletModuleError):
    """The submitted username or password is invalid."""


class AuthAccountBlocked(WalletModuleError):
    """The authenticated account is not active."""


class InvalidAuditData(WalletModuleError, ValueError):
    """The audit record data is blank, too long or otherwise invalid."""


class AuditRecordError(WalletModuleError):
    """The database refused to store the audit record."""


class InvalidLedgerEntry(WalletModuleError, ValueError):
    """The ledger entry data breaks a ledger rule (amount, sign, account...)."""


class LedgerEntryError(WalletModuleError):
    """The database refused the ledger entry (for a reason other than a repeat)."""


class DuplicateIdempotencyKey(WalletModuleError):
    """A ledger entry with this wallet and idempotency key already exists.

    The caller must NOT repeat the operation: it should read the original
    entry (ledger_service.find_entry_by_key) and return that as the result.
    """


class LedgerAppendOnlyError(WalletModuleError):
    """Someone tried to update or delete a ledger entry. The ledger is
    append-only: corrections are made with new, opposite entries."""


class InvalidUserData(WalletModuleError, ValueError):
    """Registration data is blank, too long or malformed."""


class DuplicateUser(WalletModuleError):
    """The phone number or email is already registered."""


class VerificationLevelNotFound(WalletModuleError):
    """The Basic verification level is missing (seed data not loaded)."""


class WalletNotFound(WalletModuleError):
    """No wallet exists for the given id or user."""


class AccountBlocked(WalletModuleError):
    """The wallet owner's status is Blocked."""


class InvalidAmount(WalletModuleError, ValueError):
    """A money amount is not a valid positive Decimal with 2 places."""


class InsufficientFunds(WalletModuleError):
    """The Available balance is lower than the amount to hold."""


class HoldAlreadyExists(WalletModuleError):
    """This payment already has a hold on this wallet."""


class HoldNotFound(WalletModuleError):
    """This payment has no hold on this wallet."""


class HoldAlreadyResolved(WalletModuleError):
    """The hold was already released or settled; nothing is left held."""


class SettlementAmountMismatch(WalletModuleError):
    """bill_amount + fee does not equal the amount that is held."""


class SystemAccountNotFound(WalletModuleError):
    """A required PayLink system account is missing (seed data not loaded)."""


class InvalidAgent(WalletModuleError):
    """The agent is missing, is not an Agent, or the agent data is inconsistent."""


class InvalidTopUp(WalletModuleError, ValueError):
    """The top-up method or agent data is invalid."""


class IdempotencyConflict(WalletModuleError):
    """The idempotency key was already used for a different top-up request."""


class InvalidRefund(WalletModuleError, ValueError):
    """The refund request data is invalid (blank reason, bad amount)."""


class RefundNotFound(WalletModuleError):
    """No refund exists with this id."""


class DuplicateRefundRequest(WalletModuleError):
    """The payment already has a Requested or Approved refund."""


class RefundAlreadyDecided(WalletModuleError):
    """The refund was already approved or rejected."""


class RefundNotApproved(WalletModuleError):
    """Only an Approved refund can be credited to the wallet."""


class RefundDecisionNotAllowed(WalletModuleError):
    """Only an active SupportEmployee can approve or reject a refund."""


class CustomerNotFound(WalletModuleError):
    """No Customer has this id (unknown id, or the user has another role)."""


class AlreadyVerified(WalletModuleError):
    """The customer already has the Verified level."""


class InvalidDailyLimit(WalletModuleError, ValueError):
    """A daily limit that is not a positive Decimal with at most 2 places."""
