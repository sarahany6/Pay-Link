"""The event base class and the events PayLink publishes.

An event is a fact that already happened. event_id is built from the event's
type and its business key, so publishing the same fact twice gives the same id
and a consumer can recognise the duplicate.
"""

import json
import uuid
from dataclasses import asdict, dataclass, fields
from decimal import Decimal
from typing import ClassVar

PAYMENTS_STREAM = "paylink.payments"
SETTLEMENTS_STREAM = "paylink.settlements"

_REGISTRY: dict[str, type["DomainEvent"]] = {}


@dataclass(frozen=True)
class DomainEvent:
    stream: ClassVar[str]

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        _REGISTRY[cls.__name__] = cls

    @property
    def event_type(self) -> str:
        return type(self).__name__

    @property
    def key(self) -> str:
        raise NotImplementedError

    @property
    def event_id(self) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"paylink:{self.event_type}:{self.key}"))

    def to_json(self) -> str:
        """Money goes as text, never as a float."""
        return json.dumps({"type": self.event_type, "data": asdict(self)}, default=str)


@dataclass(frozen=True)
class _PaymentEvent(DomainEvent):
    stream: ClassVar[str] = PAYMENTS_STREAM

    payment_id: int
    reference: str
    customer_id: int
    amount: Decimal
    reason: str | None = None

    @property
    def key(self) -> str:
        return self.reference


@dataclass(frozen=True)
class PaymentCompleted(_PaymentEvent):
    pass


@dataclass(frozen=True)
class PaymentFailed(_PaymentEvent):
    pass


@dataclass(frozen=True)
class PaymentUnknown(_PaymentEvent):
    """The customer is told the payment is still being processed (hard case 2)."""


@dataclass(frozen=True)
class SettlementFileReceived(DomainEvent):
    stream: ClassVar[str] = SETTLEMENTS_STREAM

    settlement_file_id: int

    @property
    def key(self) -> str:
        return str(self.settlement_file_id)


def event_from_json(text: str) -> DomainEvent:
    """Rebuild an event. Raises ValueError, KeyError or TypeError on bad input."""
    message = json.loads(text)
    cls = _REGISTRY[message["type"]]
    data = message["data"]
    if "amount" in (field.name for field in fields(cls)):
        data["amount"] = Decimal(data["amount"])
    return cls(**data)
