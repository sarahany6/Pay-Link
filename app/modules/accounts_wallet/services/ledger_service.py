"""Ledger: the append-only record of every money movement.

Rules this file enforces
- Money is Decimal with at most 2 effective decimal places, never float.
- A wallet balance is never stored: it is SUM(amount) over ledger_entries,
  separately for the Available and Held buckets.
- Entries are append-only. ORM updates/deletes are blocked.
- Every entry needs an audit_record_id.
- Commission: positive on an Agent wallet; negative on a system account.
- FeeIncome: positive on a system account only.
- AgentCash requires agent_id, but the TopUp service validates the Agent role.
- This service flushes only; it never commits or rolls back the caller's
  transaction. Multi-row operations must be atomic at the caller level.
- Idempotency keys are for TopUp only.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, getcontext

from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, object_session

from app.modules.accounts_wallet.models import LedgerEntry, User, Wallet
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateIdempotencyKey,
    InvalidLedgerEntry,
    LedgerAppendOnlyError,
    LedgerEntryError,
)

AVAILABLE = "Available"
HELD = "Held"
BUCKETS = (AVAILABLE, HELD)

TOP_UP = "TopUp"
HOLD = "Hold"
RELEASE = "Release"
CHARGE = "Charge"
FEE_INCOME = "FeeIncome"
COMMISSION = "Commission"
REFUND_CREDIT = "RefundCredit"
ENTRY_TYPES = (
    TOP_UP,
    HOLD,
    RELEASE,
    CHARGE,
    FEE_INCOME,
    COMMISSION,
    REFUND_CREDIT,
)

SIMULATED_CARD = "SimulatedCard"
AGENT_CASH = "AgentCash"
TOP_UP_METHODS = (SIMULATED_CARD, AGENT_CASH)

AGENT_ROLE = "Agent"

MAX_IDEMPOTENCY_KEY = 100
IDEMPOTENCY_CONSTRAINT = "uq_ledger_entries_wallet_id_idempotency_key"

_MONEY_QUANTUM = Decimal("0.01")
_MAX_ABS_AMOUNT = Decimal("9999999999.99")

# (entry_type, bucket) -> required sign.
# Commission sign depends on which account receives the entry.
_SIGNS: dict[tuple[str, str], int | None] = {
    (TOP_UP, AVAILABLE): +1,
    (REFUND_CREDIT, AVAILABLE): +1,
    (HOLD, AVAILABLE): -1,
    (HOLD, HELD): +1,
    (RELEASE, AVAILABLE): +1,
    (RELEASE, HELD): -1,
    (CHARGE, HELD): -1,
    (FEE_INCOME, AVAILABLE): +1,
    (COMMISSION, AVAILABLE): None,
}


@dataclass(frozen=True)
class Balances:
    """A wallet's balances, both exact Decimals with 2 places."""

    available: Decimal
    held: Decimal


def _validate_amount(amount: Decimal) -> None:
    """Validate Decimal money against NUMERIC(12,2)."""
    if not isinstance(amount, Decimal):
        raise InvalidLedgerEntry("amount must be a Decimal (never float, int or str)")

    try:
        if not amount.is_finite():
            raise InvalidLedgerEntry("amount must be a finite number")

        if amount == 0:
            raise InvalidLedgerEntry("amount must not be zero")

        # Check range before quantize. copy_abs() does not round the value.
        if amount.copy_abs() > _MAX_ABS_AMOUNT:
            raise InvalidLedgerEntry("amount is too large")

        # Reject values below the Decimal context's supported range.
        if amount.adjusted() < getcontext().Emin:
            raise InvalidLedgerEntry("amount is not a valid money amount")

        # Trailing zeros are allowed: 10.500 is effectively 10.50.
        if amount != amount.quantize(_MONEY_QUANTUM):
            raise InvalidLedgerEntry("amount must have at most 2 decimal places")

    except InvalidOperation as exc:
        raise InvalidLedgerEntry("amount is not a valid money amount") from exc


def clean_idempotency_key(key: str) -> str:
    """Validate and normalize a TopUp idempotency key."""
    if key is None:
        raise InvalidLedgerEntry("idempotency_key is required")

    if not isinstance(key, str):
        raise InvalidLedgerEntry("idempotency_key must be text")

    cleaned = key.strip()

    if not cleaned:
        raise InvalidLedgerEntry("idempotency_key must not be blank")

    if len(cleaned) > MAX_IDEMPOTENCY_KEY:
        raise InvalidLedgerEntry(
            f"idempotency_key must be at most {MAX_IDEMPOTENCY_KEY} characters"
        )

    return cleaned


def _validate_key(
    key: str | None, entry_type: str, wallet_id: int | None
) -> str | None:
    if key is None:
        return None

    if entry_type != TOP_UP:
        raise InvalidLedgerEntry("only TopUp entries carry an idempotency_key")

    if wallet_id is None:
        raise InvalidLedgerEntry("an idempotency_key needs a wallet entry")

    return clean_idempotency_key(key)


def _require_aware(moment: datetime) -> datetime:
    if not isinstance(moment, datetime):
        raise InvalidLedgerEntry("created_at must be a datetime")

    if moment.tzinfo is None or moment.utcoffset() is None:
        raise InvalidLedgerEntry("created_at must be timezone-aware")

    return moment


def _validate_entry(
    *,
    entry_type: str,
    bucket: str,
    amount: Decimal,
    wallet_id: int | None,
    system_account_id: int | None,
    agent_id: int | None,
    top_up_method: str | None,
) -> None:
    if (wallet_id is None) == (system_account_id is None):
        raise InvalidLedgerEntry(
            "an entry belongs to exactly one of wallet_id or system_account_id"
        )

    if entry_type not in ENTRY_TYPES:
        raise InvalidLedgerEntry(f"unknown entry_type: {entry_type!r}")

    if bucket not in BUCKETS:
        raise InvalidLedgerEntry(f"unknown bucket: {bucket!r}")

    _validate_amount(amount)

    if system_account_id is not None and bucket != AVAILABLE:
        raise InvalidLedgerEntry("system account entries use the Available bucket")

    if entry_type == FEE_INCOME and system_account_id is None:
        raise InvalidLedgerEntry("FeeIncome belongs to a system account")

    if entry_type in (CHARGE, HOLD, RELEASE, TOP_UP, REFUND_CREDIT):  # noqa: SIM102
        if wallet_id is None:
            raise InvalidLedgerEntry(f"{entry_type} belongs to a wallet")

    if (entry_type, bucket) not in _SIGNS:
        raise InvalidLedgerEntry(
            f"{entry_type} is not allowed in the {bucket} bucket"
        )

    required = _SIGNS[(entry_type, bucket)]

    if required is not None and (amount > 0) != (required > 0):
        sign = "positive" if required > 0 else "negative"
        raise InvalidLedgerEntry(f"{entry_type} in {bucket} must be {sign}")

    if entry_type == COMMISSION:
        # Commission credits an Agent wallet and debits a system account.
        if wallet_id is not None and amount < 0:
            raise InvalidLedgerEntry("Commission on a wallet must be positive")

        if system_account_id is not None and amount > 0:
            raise InvalidLedgerEntry(
                "Commission on a system account must be negative"
            )

    if top_up_method is not None and top_up_method not in TOP_UP_METHODS:
        raise InvalidLedgerEntry(f"unknown top_up_method: {top_up_method!r}")

    if (top_up_method is not None) != (entry_type == TOP_UP):
        raise InvalidLedgerEntry(
            "top_up_method is required for TopUp and only then"
        )

    if (top_up_method == AGENT_CASH) != (agent_id is not None):
        raise InvalidLedgerEntry("agent_id is required for AgentCash and only then")


def _require_agent_wallet(session: Session, wallet_id: int) -> None:
    """A positive Commission may only be credited to an Agent's wallet."""
    role = session.scalar(
        select(User.role)
        .join(Wallet, Wallet.user_id == User.id)
        .where(Wallet.id == wallet_id)
    )

    if role is None:
        raise InvalidLedgerEntry(f"wallet {wallet_id} does not exist")

    if role != AGENT_ROLE:
        raise InvalidLedgerEntry(
            "a Commission can only be credited to the wallet of an Agent"
        )


def _constraint_name(exc: IntegrityError) -> str | None:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def create_entry(
    session: Session,
    *,
    audit_record_id: int,
    entry_type: str,
    bucket: str,
    amount: Decimal,
    wallet_id: int | None = None,
    system_account_id: int | None = None,
    agent_id: int | None = None,
    payment_id: int | None = None,
    top_up_method: str | None = None,
    idempotency_key: str | None = None,
    created_at: datetime | None = None,
) -> LedgerEntry:
    """Append one ledger entry and return it after flushing."""
    _validate_entry(
        entry_type=entry_type,
        bucket=bucket,
        amount=amount,
        wallet_id=wallet_id,
        system_account_id=system_account_id,
        agent_id=agent_id,
        top_up_method=top_up_method,
    )

    idempotency_key = _validate_key(idempotency_key, entry_type, wallet_id)

    if created_at is None:
        created_at = datetime.now(UTC)
    else:
        created_at = _require_aware(created_at)

    if entry_type == COMMISSION and wallet_id is not None:
        _require_agent_wallet(session, wallet_id)

    entry = LedgerEntry(
        wallet_id=wallet_id,
        system_account_id=system_account_id,
        agent_id=agent_id,
        payment_id=payment_id,
        audit_record_id=audit_record_id,
        entry_type=entry_type,
        bucket=bucket,
        amount=amount,
        created_at=created_at,
        top_up_method=top_up_method,
        idempotency_key=idempotency_key,
    )

    try:
        with session.begin_nested():
            session.add(entry)
            session.flush()

    except IntegrityError as exc:
        if _constraint_name(exc) == IDEMPOTENCY_CONSTRAINT:
            raise DuplicateIdempotencyKey(
                f"idempotency_key {idempotency_key!r} was already used "
                f"for wallet {wallet_id}"
            ) from exc

        raise LedgerEntryError(
            "the database refused the ledger entry"
        ) from exc

    except SQLAlchemyError as exc:
        raise LedgerEntryError(
            "the database refused the ledger entry"
        ) from exc

    return entry


def get_balances(session: Session, wallet_id: int) -> Balances:
    """Calculate Available and Held balances using SUM over ledger entries."""
    rows = session.execute(
        select(
            LedgerEntry.bucket,
            func.coalesce(func.sum(LedgerEntry.amount), 0),
        )
        .where(LedgerEntry.wallet_id == wallet_id)
        .group_by(LedgerEntry.bucket)
    ).all()

    totals = {bucket: Decimal(total) for bucket, total in rows}

    return Balances(
        available=totals.get(AVAILABLE, Decimal(0)).quantize(_MONEY_QUANTUM),
        held=totals.get(HELD, Decimal(0)).quantize(_MONEY_QUANTUM),
    )


def get_held_for_payment(
    session: Session, wallet_id: int, payment_id: int
) -> Decimal:
    """Return the outstanding Held amount for one payment."""
    total = session.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.wallet_id == wallet_id,
            LedgerEntry.payment_id == payment_id,
            LedgerEntry.bucket == HELD,
        )
    )

    return Decimal(total).quantize(_MONEY_QUANTUM)


def entry_types_for_payment(
    session: Session, wallet_id: int, payment_id: int
) -> set[str]:
    """Return the entry types already recorded for this payment and wallet."""
    return set(
        session.scalars(
            select(LedgerEntry.entry_type)
            .where(
                LedgerEntry.wallet_id == wallet_id,
                LedgerEntry.payment_id == payment_id,
            )
            .distinct()
        )
    )


def find_entry_by_key(
    session: Session, wallet_id: int, idempotency_key: str
) -> LedgerEntry | None:
    """Find a wallet's TopUp entry by a validated, normalized key."""
    key = clean_idempotency_key(idempotency_key)

    return session.scalars(
        select(LedgerEntry).where(
            LedgerEntry.wallet_id == wallet_id,
            LedgerEntry.idempotency_key == key,
        )
    ).first()


# ---- append-only guard ------------------------------------------------------


@event.listens_for(LedgerEntry, "before_update")
def _block_update(mapper, connection, target):
    session = object_session(target)

    if session is not None and session.is_modified(
        target, include_collections=False
    ):
        raise LedgerAppendOnlyError("ledger entries are append-only: no updates")


@event.listens_for(LedgerEntry, "before_delete")
def _block_delete(mapper, connection, target):
    raise LedgerAppendOnlyError("ledger entries are append-only: no deletes")
