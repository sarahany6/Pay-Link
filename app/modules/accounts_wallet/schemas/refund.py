
"""
Pydantic schemas for wallet refund operations.

This module defines:
- Refund creation requests.
- Refund approval and rejection requests.
- Refund credit requests.
- Refund response structures.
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

# Supported refund statuses.
# These values must match the Refund model database constraint.
RefundStatus = Literal["Requested", "Approved", "Rejected"]


# Refund reason and decision reason are stored as VARCHAR(255).
ReasonText = Annotated[
    str,
    Field(min_length=1, max_length=255),
]


class _Request(BaseModel):
    """Shared validation settings for refund request schemas."""

    model_config = ConfigDict(
        # Reject unknown fields to prevent accidental or unauthorized input.
        extra="forbid",

        # Automatically remove leading and trailing whitespace.
        str_strip_whitespace=True,
    )


class RefundCreateRequest(_Request):
    """Input data required to create a refund request."""

    # Payment associated with the refund.
    payment_id: EntityId

    # Customer requesting the refund.
    # The route must derive this ID from the authenticated user,
    # not trust a customer_id supplied by the client.
    customer_id: EntityId

    # Requested refund amount.
    # Must be positive and use Decimal-based money validation.
    amount: PositiveMoney

    # Customer's explanation for requesting the refund.
    reason: ReasonText


class RefundApproveRequest(_Request):
    """Input data required to approve a refund."""

    refund_id: EntityId

    # Support employee making the decision.
    # The route must obtain this ID from trusted authentication.
    decided_by_user_id: EntityId

    # Optional explanation for the approval decision.
    # The service allows approval without a decision reason.
    decision_reason: ReasonText | None = None


class RefundRejectRequest(_Request):
    """Input data required to reject a refund."""

    refund_id: EntityId

    # Support employee making the rejection decision.
    # The route must obtain this ID from trusted authentication.
    decided_by_user_id: EntityId

    # A rejection requires a non-empty explanation.
    decision_reason: ReasonText


class RefundCreditRequest(_Request):
    """Input data required to credit an approved refund to a wallet."""

    refund_id: EntityId

    # Audit information describing who performed the credit operation.
    who: WhoText
    why: WhyText

    # Optional user ID for the audit record.
    # A future authenticated route must derive this from authentication.
    performed_by_user_id: EntityId | None = None

    # Amount is intentionally excluded.
    # The service obtains the amount from the approved Refund record.
    # This prevents the client from changing the credited amount.


class RefundResponse(BaseModel):
    """Refund information returned by the application."""

    # Allows Pydantic to read values directly from SQLAlchemy objects.
    model_config = ConfigDict(from_attributes=True)

    id: EntityId
    payment_id: EntityId
    customer_id: EntityId

    # The stored refund amount.
    amount: PositiveMoney

    # Must be one of the supported refund statuses.
    status: RefundStatus

    reason: str

    # The model uses DateTime(timezone=True).
    # datetime provides proper validation and serialization.
    requested_at: datetime

    # Decision information remains empty until the refund is approved
    # or rejected.
    decided_by_user_id: EntityId | None = None
    decision_reason: str | None = None
    decided_at: datetime | None = None

    # Filled only after the refund has been credited to the wallet.
    credit_ledger_entry_id: EntityId | None = None


class RefundCreditResponse(BaseModel):
    """Result returned after attempting to credit an approved refund."""

    # Supports reading from the RefundCreditResult dataclass
    # returned by credit_refund().
    model_config = ConfigDict(from_attributes=True)

    # Updated refund record.
    refund: RefundResponse

    # Ledger entry created for the refund credit.
    entry: LedgerEntryResponse

    # True: a new ledger entry was created.
    # False: the refund was already credited and the existing entry returned.
    created: bool
