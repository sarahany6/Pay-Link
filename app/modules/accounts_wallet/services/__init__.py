"""Public API for the Accounts and Wallet services.

Services are imported lazily to avoid circular imports.
"""

from importlib import import_module

_EXPORTS = {
    # Service modules
    "account_service": ("account_service", None),
    "ledger_service": ("ledger_service", None),
    "wallet_service": ("wallet_service", None),

    # Errors other modules translate (the pay-a-bill flow turns these two
    # into a Rejected payment)
    "AccountBlocked": ("exceptions", "AccountBlocked"),
    "InsufficientFunds": ("exceptions", "InsufficientFunds"),

    # Errors of the verification service (the admin routes translate them)
    "AlreadyVerified": ("exceptions", "AlreadyVerified"),
    "CustomerNotFound": ("exceptions", "CustomerNotFound"),
    "InvalidDailyLimit": ("exceptions", "InvalidDailyLimit"),
    "VerificationLevelNotFound": ("exceptions", "VerificationLevelNotFound"),

    # Account service
    "register_customer": ("account_service", "register_customer"),

    # Audit service
    "record_audit": ("audit_service", "record_audit"),

    # Ledger service
    "clean_idempotency_key": ("ledger_service", "clean_idempotency_key"),
    "create_entry": ("ledger_service", "create_entry"),
    "entry_types_for_payment": ("ledger_service", "entry_types_for_payment"),
    "find_entry_by_key": ("ledger_service", "find_entry_by_key"),
    "get_balances": ("ledger_service", "get_balances"),
    "get_held_for_payment": ("ledger_service", "get_held_for_payment"),

    # Refund service
    "approve_refund": ("refund_service", "approve_refund"),
    "credit_refund": ("refund_service", "credit_refund"),
    "get_refund": ("refund_service", "get_refund"),
    "reject_refund": ("refund_service", "reject_refund"),
    "request_refund": ("refund_service", "request_refund"),

    # Verification service (admin: upgrade a customer, edit a daily limit)
    "VerificationLevelLimit": ("verification_service", "VerificationLevelLimit"),
    "set_daily_limit": ("verification_service", "set_daily_limit"),
    "upgrade_to_verified": ("verification_service", "upgrade_to_verified"),

    # Velocity block (used by Fraud Checks)
    "apply_velocity_block": ("velocity_block_service", "apply_velocity_block"),

    # Top-up service
    "top_up": ("topup_service", "top_up"),

    # Wallet service
    "get_wallet": ("wallet_service", "get_wallet"),
    "get_wallet_balances": ("wallet_service", "get_wallet_balances"),
    "get_wallet_for_user": ("wallet_service", "get_wallet_for_user"),
    "hold_funds": ("wallet_service", "hold_funds"),
    "release_funds": ("wallet_service", "release_funds"),
    "settle_funds": ("wallet_service", "settle_funds"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str):
    """Load a service or public function only when requested."""
    if name not in _EXPORTS:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}"
        )

    module_name, attribute_name = _EXPORTS[name]
    module = import_module(f".{module_name}", __name__)

    value = module if attribute_name is None else getattr(
        module, attribute_name
    )

    globals()[name] = value
    return value
