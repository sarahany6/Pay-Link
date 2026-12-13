"""Wallet schemas (Pydantic v2): the shapes of the data that enter and leave
the Wallet API.

A schema only describes and checks data. It never touches the database, never
calculates a balance or a commission, never creates ledger entries and knows
nothing about transactions or payment ownership. That work stays in
wallet_service and ledger_service.

Two kinds of schema live here:
- Request schemas (what a caller sends): strict, because they are untrusted.
  They mirror the keyword arguments of hold_funds, release_funds and
  settle_funds.
- Response schemas (what the API returns): built from the objects the
  services return (Balances, LedgerEntry and the HoldResult / ReleaseResult /
  SettlementResult dataclasses) with `from_attributes=True`.

Money rules (the same as the ERD's NUMERIC(12,2) and the services):
- Python type is Decimal, never float.
- At most 2 effective decimal places ("10.50" and "10.500" are fine, "10.505"
  is not) and at most 9999999999.99.
- In JSON, send money as a string ("100.50") or an integer. A JSON number with
  a fraction (100.5) reaches Python as a float and is rejected on purpose,
  because a float cannot hold most decimal amounts exactly.
- Responses write money as a string with exactly 2 decimals ("100.50").
"""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
)

# ---- limits copied from the database and the audit service -------------------
MAX_MONEY = Decimal("9999999999.99")  # NUMERIC(12,2)
MAX_ID = 2**63 - 1  # BIGINT
MAX_WHO = 100  # audit_records.who VARCHAR(100)
MAX_WHY = 255  # audit_records.why VARCHAR(255)

_QUANTUM = Decimal("0.01")
_PLAIN_DECIMAL = re.compile(r"[+-]?[0-9]+(\.[0-9]+)?")


# ---- money -----------------------------------------------------------------------
def _parse_money(value: Any) -> Decimal:
    """Turn the raw input into an exact Decimal with 2 places, or raise.

    Runs BEFORE Pydantic's own Decimal conversion, so a float is refused
    before it can be silently converted.
    """
    if isinstance(value, (bool, float)):
        raise ValueError(  # noqa: TRY004
            "send money as a string such as '100.50' or as an integer, never a float"
        )
    if isinstance(value, str):
        text = value.strip()
        if not _PLAIN_DECIMAL.fullmatch(text):
            raise ValueError("must be a plain decimal number such as '100.50'")
        number = Decimal(text)
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, Decimal):
        number = value
    else:
        raise ValueError("must be a decimal string, an integer or a Decimal")  # noqa: TRY004

    if not number.is_finite():
        raise ValueError("must be a finite number")
    # Range first, so the quantize below can never overflow.
    if number.copy_abs() > MAX_MONEY:
        raise ValueError(f"must not be more than {MAX_MONEY}")
    try:
        rounded = number.quantize(_QUANTUM)
    except InvalidOperation as exc:
        raise ValueError("is not a valid money amount") from exc
    if rounded != number:
        raise ValueError("must have at most 2 decimal places")
    return rounded


def _check_positive(value: Decimal) -> Decimal:
    if value <= 0:
        raise ValueError("must be greater than zero")
    return value


def _check_non_negative(value: Decimal) -> Decimal:
    if value < 0:
        raise ValueError("must be zero or more")
    return value


def _format_money(value: Decimal) -> str:
    """Always 2 decimals and never scientific notation: '100.50', '-102.50'."""
    return format(value.quantize(_QUANTUM), "f")


# Input types (validated).
PositiveMoney = Annotated[
    Decimal, BeforeValidator(_parse_money), AfterValidator(_check_positive)
]
NonNegativeMoney = Annotated[
    Decimal, BeforeValidator(_parse_money), AfterValidator(_check_non_negative)
]
# Output type: a Decimal in Python, a 2-decimal string in JSON. Signed, because
# ledger rows can be negative.
MoneyOut = Annotated[
    Decimal, PlainSerializer(_format_money, return_type=str, when_used="json")
]

# ---- other building blocks ---------------------------------------------------------
EntityId = Annotated[int, Field(strict=True, gt=0, le=MAX_ID)]
WhoText = Annotated[str, Field(min_length=1, max_length=MAX_WHO)]
WhyText = Annotated[str, Field(min_length=1, max_length=MAX_WHY)]

EntryType = Literal[
    "TopUp", "Hold", "Release", "Charge", "FeeIncome", "Commission", "RefundCredit"
]
Bucket = Literal["Available", "Held"]


# =====================================================================================
# Requests
# =====================================================================================
class _Request(BaseModel):
    # extra="forbid": a misspelled or unexpected field is an error, not ignored.
    # str_strip_whitespace: "  text " becomes "text" before the length checks.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class WalletOperationRequest(_Request):
    """Fields every wallet operation needs (the audit record needs who and why)."""

    wallet_id: EntityId = Field(description="Wallet whose funds are moved.")
    payment_id: EntityId = Field(
        description="Payment this operation belongs to. It identifies the hold."
    )
    who: WhoText = Field(description="Actor written to the audit record.")
    why: WhyText = Field(description="Reason written to the audit record.")
    performed_by_user_id: EntityId | None = Field(
        default=None,
        description="User who acted; leave out for system actors (e.g. scheduler).",
    )


class HoldRequest(WalletOperationRequest):
    """Input of wallet_service.hold_funds."""

    amount: PositiveMoney = Field(
        description="Total to reserve: bill amount plus fee. Greater than zero."
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "wallet_id": 1,
                    "payment_id": 42,
                    "amount": "102.50",
                    "who": "PaymentService",
                    "why": "Reserve funds for payment 42",
                }
            ]
        }
    )


class ReleaseRequest(WalletOperationRequest):
    """Input of wallet_service.release_funds.

    No amount: the service always releases the whole amount still held for
    the payment.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "wallet_id": 1,
                    "payment_id": 42,
                    "who": "PaymentService",
                    "why": "Payment 42 failed",
                }
            ]
        }
    )


class SettleRequest(WalletOperationRequest):
    """Input of wallet_service.settle_funds.

    fee and commission are decided by the Fees and Commissions module and
    arrive already calculated; this schema never computes them. Whether
    bill_amount + fee equals the held amount, and whether commission fits the
    fee and agent_id, is checked by the service.
    """

    bill_amount: PositiveMoney = Field(description="Bill amount. Greater than zero.")
    fee: NonNegativeMoney = Field(description="Service fee. Zero or more.")
    agent_id: EntityId | None = Field(
        default=None, description="Agent who earns the commission, if any."
    )
    commission: NonNegativeMoney = Field(
        default=Decimal("0.00"), description="Agent commission. Zero or more."
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "wallet_id": 1,
                    "payment_id": 42,
                    "bill_amount": "100.00",
                    "fee": "2.50",
                    "agent_id": 7,
                    "commission": "1.00",
                    "who": "PaymentService",
                    "why": "Payment 42 completed",
                }
            ]
        }
    )


# =====================================================================================
# Responses
# =====================================================================================
class _Response(BaseModel):
    # from_attributes lets Pydantic read an ORM object or a dataclass:
    #   HoldResponse.model_validate(hold_result)
    model_config = ConfigDict(from_attributes=True)


class WalletBalanceResponse(_Response):
    """Balances of one wallet.

    wallet_service.get_wallet_balances returns only the two amounts
    (Balances.available / .held), so the route builds this response with
    wallet_id and currency taken from the Wallet row.
    """

    wallet_id: int
    currency: str
    available_balance: MoneyOut
    held_balance: MoneyOut


class LedgerEntryResponse(_Response):
    """One ledger row as returned by hold, release and settle."""

    id: int
    entry_type: EntryType
    bucket: Bucket
    amount: MoneyOut  # signed
    wallet_id: int | None  # exactly one of wallet_id / system_account_id is set
    system_account_id: int | None
    payment_id: int | None
    audit_record_id: int
    created_at: datetime


class HoldResponse(_Response):
    """Output of hold_funds (HoldResult)."""

    available_entry: LedgerEntryResponse  # Hold, Available, negative
    held_entry: LedgerEntryResponse  # Hold, Held, positive


class ReleaseResponse(_Response):
    """Output of release_funds (ReleaseResult)."""

    available_entry: LedgerEntryResponse  # Release, Available, positive
    held_entry: LedgerEntryResponse  # Release, Held, negative


class SettleResponse(_Response):
    """Output of settle_funds (SettlementResult)."""

    charge: LedgerEntryResponse
    fee_income: LedgerEntryResponse | None = None  # None when the fee is 0
    commission_credit: LedgerEntryResponse | None = None  # None: no commission
    commission_debit: LedgerEntryResponse | None = None
