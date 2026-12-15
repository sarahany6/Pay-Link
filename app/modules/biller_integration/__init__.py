"""Public interface of the biller_integration module.

Other modules import ONLY from here, never from adapters/ directly.
"""

from app.modules.biller_integration.adapters.base import (  # noqa: F401
    BillerAdapter, BillerOutcome, BillerResult, BillerUnavailableError)
from app.modules.biller_integration.factory import (  # noqa: F401
    UnknownBillerError, get_adapter)
from app.modules.biller_integration.callbacks import (  # noqa: F401
    register_callback_handler)

__all__ = [
    "BillerAdapter",
    "BillerOutcome",
    "BillerResult",
    "BillerUnavailableError",
    "UnknownBillerError",
    "get_adapter",
    "register_callback_handler"
]
