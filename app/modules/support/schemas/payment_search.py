"""Response schemas for Support payment search and state history."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class PaymentStateChangeResponse(BaseModel):
    """A single immutable payment-state history record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    from_state: str | None
    to_state: str
    changed_at: datetime
    trigger_source: str
    reason: str | None


class PaymentSearchResponse(BaseModel):
    """Payment details and the complete ordered state history."""

    id: int
    reference: str
    customer_id: int
    agent_id: int | None
    biller_service_id: int
    bill_amount: Decimal
    fee: Decimal
    total_amount: Decimal
    state: str
    status_reason: str | None
    biller_reference: str | None
    created_at: datetime
    state_history: list[PaymentStateChangeResponse]
