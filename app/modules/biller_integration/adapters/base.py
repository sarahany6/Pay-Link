"""The common interface every biller adapter implements (Adapter pattern).

The rest of PayLink talks only to BillerAdapter and BillerResult, so it never
needs to know whether a biller speaks JSON, XML or callbacks.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class BillerOutcome(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"      # the biller clearly refused
    PENDING = "pending"    # accepted, final result comes by callback
    UNKNOWN = "unknown"    # timeout or unclear answer: money stays held


@dataclass(frozen=True)
class BillerResult:
    outcome: BillerOutcome
    biller_reference: str | None = None
    error_code: str | None = None
    reason: str | None = None


class BillerUnavailableError(Exception):
    """Raised by inquire() when the biller cannot be reached."""


class BillerAdapter(ABC):
    @abstractmethod
    def inquire(self, account_number: str) -> Decimal:
        """Return the amount due for this account."""

    @abstractmethod
    def pay(self, payment_reference: str, account_number: str,
            amount: Decimal) -> BillerResult:
        """Send the payment. Never raises on timeouts or server errors."""

    @abstractmethod
    def query_status(self, payment_reference: str) -> BillerResult:
        """Ask the biller what happened to an earlier payment."""
        