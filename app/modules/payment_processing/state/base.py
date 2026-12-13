from abc import ABC, abstractmethod
from typing import ClassVar


class InvalidTransition(Exception):
    """Raised when a payment tries to move to a state it is not allowed to reach."""


class PaymentState(ABC):
    """Base class for every payment state.

    A state object holds no data: it only knows its own name and which
    states may come next. __slots__ = () means no instance attributes can
    exist, so a state object cannot be changed after it is created.
    """

    __slots__ = ()

    name: ClassVar[str]

    @abstractmethod
    def allowed_next(self) -> tuple[type["PaymentState"], ...]:
        """Return the state classes this state is allowed to move to."""

    def transition_to(self, target_name: str) -> "PaymentState":
        """Return the next state object, or raise InvalidTransition."""
        for next_class in self.allowed_next():
            if next_class.name == target_name:
                return next_class()
        raise InvalidTransition(f"Cannot move from {self.name} to {target_name}")
