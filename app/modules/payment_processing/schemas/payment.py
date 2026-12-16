"""Request and response schemas of the payment API routes.

Requests refuse unknown fields (extra="forbid"): the client can never send a
bill amount, a fee, a total to charge or an agent id. The amount always comes
from the biller; the client only confirms the total it saw (expected_total).
Responses never contain customer_inputs (they are the customer's private data).
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

EntityId = Annotated[int, Field(gt=0)]
Money = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
IdempotencyKey = Annotated[str, Field(min_length=1, max_length=100)]  # payments column size
CustomerInputs = Annotated[dict[str, str], Field(max_length=20)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InquiryRequest(_Request):
    """Which service to pay and the customer's inputs (e.g. the meter number)."""

    biller_service_id: EntityId
    customer_inputs: CustomerInputs


class InquiryResponse(BaseModel):
    """The bill as the biller states it now, with PayLink's fee."""

    biller_service_id: int
    bill_amount: Decimal
    fee: Decimal
    total: Decimal


class PayRequest(InquiryRequest):
    """The inquiry's data, plus what makes the payment safe to send twice."""

    idempotency_key: IdempotencyKey = Field(
        description="Chosen by the client; sending the same key again returns the first payment."
    )
    expected_total: Money = Field(
        description="The total the client was shown; 409 if the bill changed since."
    )
    customer_id: EntityId | None = Field(
        default=None, description="Agents only: the customer they pay for."
    )


class PaymentResponse(BaseModel):
    """One payment as its customer or agent may see it."""

    reference: str
    state: str
    status_reason: str | None
    bill_amount: Decimal
    fee: Decimal
    total: Decimal
    biller_reference: str | None
    agent_id: int | None
    created_at: datetime
    message: str


class PayResponse(PaymentResponse):
    created: bool = Field(
        description="True for a new payment, False when the key was already used."
    )
