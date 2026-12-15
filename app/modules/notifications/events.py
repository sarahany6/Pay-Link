"""Event sent by Payment Processing when a payment reaches an outcome."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class PaymentOutcomeEvent:
    payment_id: int
    customer_id: int
    outcome: str  # Completed, Failed or Unknown
    reference: str
    amount: Decimal
    reason: str | None = None
