"""Support schemas (Pydantic v2): request and response shapes of the Support API."""

from app.modules.support.schemas.account_status import (
    AccountStatusResponse,
    BlockAccountRequest,
    UnblockAccountRequest,
)

__all__ = [
    "AccountStatusResponse",
    "BlockAccountRequest",
    "UnblockAccountRequest",
]
