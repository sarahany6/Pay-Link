
"""
Pydantic schemas for wallet top-up operations.

This module defines:
- Accepted top-up methods.
- Top-up request validation.
- Top-up response structures.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.accounts_wallet.schemas.wallet import (
    EntityId,
    LedgerEntryResponse,
    PositiveMoney,
    WhoText,
    WhyText,
)

# Only these top-up methods are currently supported.
TopUpMethod = Literal["SimulatedCard", "AgentCash"]


# Unique request key used to prevent duplicate top-up operations.
# The service is responsible for enforcing idempotency.
IdempotencyKey = Annotated[
    str,
    Field(min_length=1, max_length=100),
]


class TopUpRequest(BaseModel):
    """Input data required to request a wallet top-up."""

    model_config = ConfigDict(
        # Reject unknown fields instead of silently accepting them.
        extra="forbid",
        # Remove leading and trailing whitespace from string fields.
        str_strip_whitespace=True,
    )

    wallet_id: EntityId
    amount: PositiveMoney
    method: TopUpMethod
    idempotency_key: IdempotencyKey

    # Audit information describing who initiated the operation and why.
    who: WhoText
    why: WhyText

    # Required for AgentCash and forbidden for SimulatedCard.
    agent_id: EntityId | None = None

    # Optional audit user ID.
    # A future authenticated route must derive this from the trusted
    # authenticated identity, not accept it as proof of identity.
    performed_by_user_id: EntityId | None = None

    @model_validator(mode="after")
    def validate_agent_id(self):
        """Ensure agent_id matches the selected top-up method."""

        if self.method == "AgentCash" and self.agent_id is None:
            raise ValueError(
                "agent_id is required when method is AgentCash"
            )

        if self.method == "SimulatedCard" and self.agent_id is not None:
            raise ValueError(
                "agent_id must not be provided for SimulatedCard"
            )

        return self


class TopUpEntryResponse(LedgerEntryResponse):
    """Ledger entry details returned after a top-up operation."""

    # Method used to fund the wallet.
    top_up_method: TopUpMethod

    # Agent responsible for cash top-ups, if applicable.
    agent_id: EntityId | None = None

    # Key associated with the top-up request.
    idempotency_key: str


class TopUpResponse(BaseModel):
    """Complete result of a top-up operation."""

    model_config = ConfigDict(from_attributes=True)

    # The resulting ledger entry.
    entry: TopUpEntryResponse

    # True if a new entry was created.
    # False if an existing idempotent result was returned.
    created: bool
