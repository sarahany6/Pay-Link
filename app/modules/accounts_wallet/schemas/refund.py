
"""
Pydantic schemas for wallet refund operations.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.accounts_wallet.schemas.wallet import (
    EntityId,
    LedgerEntryResponse,
    PositiveMoney,
    WhoText,
    WhyText,
)

RefundStatus = Literal["Requested", "Approved", "Rejected"]

ReasonText = Annotated[
    str,
    Field(min_length=1, max_length=255),
]


class _Request(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )


class RefundCreateRequest(_Request):
    """Customer refund request."""

    payment_id: EntityId
    amount: PositiveMoney
    reason: ReasonText


class RefundApproveRequest(_Request):
    """Support employee approval request."""

    refund_id: EntityId
    decision_reason: ReasonText | None = None


class RefundRejectRequest(_Request):
    """Support employee rejection request."""

    refund_id: EntityId
    decision_reason: ReasonText


class RefundCreditRequest(_Request):
    """Admin request to credit an approved refund."""

    refund_id: EntityId
    who: WhoText
    why: WhyText


class RefundResponse(BaseModel):
    """Refund information returned by the application."""

    model_config = ConfigDict(from_attributes=True)

    id: EntityId
    payment_id: EntityId
    customer_id: EntityId
    amount: PositiveMoney
    status: RefundStatus
    reason: str
    requested_at: datetime
    decided_by_user_id: EntityId | None = None
    decision_reason: str | None = None
    decided_at: datetime | None = None
    credit_ledger_entry_id: EntityId | None = None


class RefundCreditResponse(BaseModel):
    """Result of a refund credit operation."""

    model_config = ConfigDict(from_attributes=True)

    refund: RefundResponse
    entry: LedgerEntryResponse
    created: bool
