"""Public API for the Support services.

Services are imported lazily to avoid circular imports.
"""

from importlib import import_module

_EXPORTS = {
    # Service modules
    "account_management_service": ("account_management_service", None),

    # Account management service
    "block_account": ("account_management_service", "block_account"),
    "unblock_account": ("account_management_service", "unblock_account"),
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
