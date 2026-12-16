"""Wallet operations: hold, release and settle funds.

Ledger shape (ERD notes + the approved settlement shape; signs are checked by
ledger_service):
  hold     Hold      Available -total  and  Held +total        (wallet)
  release  Release   Available +held   and  Held -held         (wallet)
  settle   Charge    Held -(bill + fee)                         (wallet)
           FeeIncome Available +fee   on the "Fee Income" system account
           Commission Available +commission on the agent wallet and
                      Available -commission on the "Commission Payer"
                      system account            (only when commission > 0)
A fee of 0 writes no FeeIncome and no Commission rows (ledger amount <> 0).

How duplicates are prevented (no new schema): the payment_id on the ledger rows
identifies the hold. Every operation first locks the wallet row with
SELECT ... FOR UPDATE, then reads the SUM of the Held rows of that payment:
  - hold:    a second Hold for the same payment is refused
  - release / settle: 0 still held means it was already released or settled
Because the wallet is locked, two concurrent requests are processed one after
the other, so the second one sees the first one's result. When a settlement
also pays an agent, both wallets are locked in id order (no deadlock).

Transaction ownership: these functions only flush. All rows of one operation
(audit record + ledger rows) are written inside one SAVEPOINT, so a failure
leaves no partial movement. The caller commits or rolls back.

Not done here (other modules): fee and commission amounts are computed by the
Fees and Commissions module and passed in; the commissions table row is
created by that module from the returned agent credit entry; fraud rules live
in the Fraud Checks module (only the user's Blocked status is checked here).
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import (
    LedgerEntry,
    SystemAccount,
    User,
    Wallet,
)
from app.modules.accounts_wallet.services import ledger_service
from app.modules.accounts_wallet.services.account_status_service import (
    expire_user_blocks,
)
from app.modules.accounts_wallet.services.audit_service import record_audit
from app.modules.accounts_wallet.services.exceptions import (
    AccountBlocked,
    HoldAlreadyExists,
    HoldAlreadyResolved,
    HoldNotFound,
    InsufficientFunds,
    InvalidAgent,
    InvalidAmount,
    SettlementAmountMismatch,
    SystemAccountNotFound,
    WalletNotFound,
)
from app.modules.accounts_wallet.services.ledger_service import Balances

FEE_INCOME_ACCOUNT = "Fee Income"  # system_accounts.name (seed data)
COMMISSION_PAYER_ACCOUNT = "Commission Payer"  # system_accounts.name (seed data)
BLOCKED_STATUS = "Blocked"
AGENT_ROLE = "Agent"

ZERO = Decimal("0.00")
_QUANTUM = Decimal("0.01")


@dataclass(frozen=True)
class HoldResult:
    available_entry: LedgerEntry  # Hold, Available, negative
    held_entry: LedgerEntry  # Hold, Held, positive


@dataclass(frozen=True)
class ReleaseResult:
    available_entry: LedgerEntry  # Release, Available, positive
    held_entry: LedgerEntry  # Release, Held, negative


@dataclass(frozen=True)
class SettlementResult:
    charge: LedgerEntry
    fee_income: LedgerEntry | None  # None when the fee is 0
    # the agent's credit row is what commissions.ledger_entry_id points to
    commission_credit: LedgerEntry | None  # None when there is no commission
    commission_debit: LedgerEntry | None


# ---- helpers ------------------------------------------------------------------
def _money(name: str, value: Decimal, *, allow_zero: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidAmount(f"{name} must be a finite Decimal (never float)")
    if value != value.quantize(_QUANTUM):
        raise InvalidAmount(f"{name} must have at most 2 decimal places")
    if value < 0 or (value == 0 and not allow_zero):
        raise InvalidAmount(
            f"{name} must be {'zero or more' if allow_zero else 'greater than zero'}"
        )
    return value.quantize(_QUANTUM)


def lock_wallets(session: Session, wallet_ids: set[int]) -> dict[int, Wallet]:
    """Lock wallet rows (SELECT ... FOR UPDATE), always in id order."""
    wallets = session.scalars(
        select(Wallet)
        .where(Wallet.id.in_(wallet_ids))
        .order_by(Wallet.id)
        .with_for_update()
    ).all()
    found = {wallet.id: wallet for wallet in wallets}
    for wallet_id in wallet_ids:
        if wallet_id not in found:
            raise WalletNotFound(f"wallet {wallet_id} not found")
    return found


def _system_account(session: Session, name: str) -> SystemAccount:
    account = session.scalars(
        select(SystemAccount).where(SystemAccount.name == name)
    ).first()
    if account is None:
        raise SystemAccountNotFound(f"system account {name!r} not found; seed it")
    return account


def _require_held(session: Session, wallet_id: int, payment_id: int) -> Decimal:
    """The amount still held for the payment; raises if none can be used."""
    types = ledger_service.entry_types_for_payment(session, wallet_id, payment_id)
    if ledger_service.HOLD not in types:
        raise HoldNotFound(f"payment {payment_id} has no hold on wallet {wallet_id}")
    held = ledger_service.get_held_for_payment(session, wallet_id, payment_id)
    if held == 0:
        raise HoldAlreadyResolved(
            f"the hold of payment {payment_id} was already released or settled"
        )
    return held


# ---- reading ----------------------------------------------------------------------
def get_wallet(session: Session, wallet_id: int) -> Wallet:
    wallet = session.get(Wallet, wallet_id)
    if wallet is None:
        raise WalletNotFound(f"wallet {wallet_id} not found")
    return wallet


def get_wallet_for_user(session: Session, user_id: int) -> Wallet:
    wallet = session.scalars(select(Wallet).where(Wallet.user_id == user_id)).first()
    if wallet is None:
        raise WalletNotFound(f"user {user_id} has no wallet")
    return wallet


def get_wallet_balances(session: Session, wallet_id: int) -> Balances:
    """Available and Held balance, calculated with SUM over the ledger."""
    get_wallet(session, wallet_id)
    return ledger_service.get_balances(session, wallet_id)


# ---- hold -----------------------------------------------------------------------------
def hold_funds(
    session: Session,
    *,
    wallet_id: int,
    payment_id: int,
    amount: Decimal,
    who: str,
    why: str,
    performed_by_user_id: int | None = None,
    expire_blocks: bool = True,
) -> HoldResult:
    """Move `amount` (bill + fee) from Available to Held for one payment.

    Set `expire_blocks` to False only when the caller has already expired the
    owner's blocks before starting this hold.

    Raises InvalidAmount, WalletNotFound, AccountBlocked (owner is Blocked),
    HoldAlreadyExists (this payment already has a hold) and InsufficientFunds.
    """
    amount = _money("amount", amount)

    owner_id = session.scalar(
        select(Wallet.user_id).where(Wallet.id == wallet_id)
    )
    if owner_id is None:
        raise WalletNotFound(f"wallet {wallet_id} not found")

    if expire_blocks:
        expire_user_blocks(owner_id)

    wallet = lock_wallets(session, {wallet_id})[wallet_id]

    owner = session.get(User, wallet.user_id, populate_existing=True)
    if owner is None or owner.status == BLOCKED_STATUS:
        raise AccountBlocked(f"the owner of wallet {wallet_id} is blocked")

    types = ledger_service.entry_types_for_payment(session, wallet_id, payment_id)
    if ledger_service.HOLD in types:
        raise HoldAlreadyExists(f"payment {payment_id} already has a hold")

    available = ledger_service.get_balances(session, wallet_id).available
    if available < amount:
        raise InsufficientFunds(
            f"available balance {available} is lower than the amount {amount}"
        )

    with session.begin_nested():
        audit = record_audit(
            session,
            action="HoldFunds",
            who=who,
            why=why,
            performed_by_user_id=performed_by_user_id,
            payment_id=payment_id,
        )
        common = {
            "audit_record_id": audit.id,
            "entry_type": ledger_service.HOLD,
            "wallet_id": wallet_id,
            "payment_id": payment_id,
        }
        available_entry = ledger_service.create_entry(
            session, bucket=ledger_service.AVAILABLE, amount=-amount, **common
        )
        held_entry = ledger_service.create_entry(
            session, bucket=ledger_service.HELD, amount=amount, **common
        )
    return HoldResult(available_entry=available_entry, held_entry=held_entry)


# ---- release ------------------------------------------------------------------------------
def release_funds(
    session: Session,
    *,
    wallet_id: int,
    payment_id: int,
    who: str,
    why: str,
    performed_by_user_id: int | None = None,
) -> ReleaseResult:
    """Return the whole outstanding hold of a payment to Available.

    Raises WalletNotFound, HoldNotFound and HoldAlreadyResolved (released or
    settled before). A blocked owner can still have a hold released.
    """
    lock_wallets(session, {wallet_id})
    held = _require_held(session, wallet_id, payment_id)

    with session.begin_nested():
        audit = record_audit(
            session,
            action="ReleaseFunds",
            who=who,
            why=why,
            performed_by_user_id=performed_by_user_id,
            payment_id=payment_id,
        )
        common = {
            "audit_record_id": audit.id,
            "entry_type": ledger_service.RELEASE,
            "wallet_id": wallet_id,
            "payment_id": payment_id,
        }
        available_entry = ledger_service.create_entry(
            session, bucket=ledger_service.AVAILABLE, amount=held, **common
        )
        held_entry = ledger_service.create_entry(
            session, bucket=ledger_service.HELD, amount=-held, **common
        )
    return ReleaseResult(available_entry=available_entry, held_entry=held_entry)


# ---- settle --------------------------------------------------------------------------------
def settle_funds(
    session: Session,
    *,
    wallet_id: int,
    payment_id: int,
    bill_amount: Decimal,
    fee: Decimal,
    who: str,
    why: str,
    agent_id: int | None = None,
    commission: Decimal = ZERO,
    performed_by_user_id: int | None = None,
) -> SettlementResult:
    """Turn the hold of a completed payment into the final charge.

    bill_amount + fee must equal the held amount. Writes Charge, then
    FeeIncome (if fee > 0), then the two Commission rows (if commission > 0,
    which needs agent_id). fee and commission come from the Fees and
    Commissions module.

    Raises InvalidAmount, InvalidAgent, WalletNotFound, HoldNotFound,
    HoldAlreadyResolved, SettlementAmountMismatch and SystemAccountNotFound.
    """
    bill_amount = _money("bill_amount", bill_amount)
    fee = _money("fee", fee, allow_zero=True)
    commission = _money("commission", commission, allow_zero=True)
    if commission > fee:
        raise InvalidAmount("commission cannot be more than the fee")
    if commission > 0 and agent_id is None:
        raise InvalidAgent("agent_id is required when there is a commission")

    wallet_ids = {wallet_id}
    agent_wallet_id = None
    if commission > 0:
        agent = session.get(User, agent_id)
        if agent is None or agent.role != AGENT_ROLE:
            raise InvalidAgent(f"user {agent_id} is not an agent")
        agent_wallet_id = _wallet_id_of_user(session, agent.id)
        wallet_ids.add(agent_wallet_id)

    lock_wallets(session, wallet_ids)  # id order: no deadlock between settlements

    held = _require_held(session, wallet_id, payment_id)
    total = bill_amount + fee
    if total != held:
        raise SettlementAmountMismatch(
            f"bill_amount + fee is {total} but {held} is held"
        )

    fee_account = _system_account(session, FEE_INCOME_ACCOUNT) if fee > 0 else None
    payer_account = (
        _system_account(session, COMMISSION_PAYER_ACCOUNT) if commission > 0 else None
    )

    with session.begin_nested():
        audit = record_audit(
            session,
            action="SettleFunds",
            who=who,
            why=why,
            performed_by_user_id=performed_by_user_id,
            payment_id=payment_id,
        )
        common = {"audit_record_id": audit.id, "payment_id": payment_id}
        charge = ledger_service.create_entry(
            session,
            entry_type=ledger_service.CHARGE,
            bucket=ledger_service.HELD,
            amount=-total,
            wallet_id=wallet_id,
            **common,
        )
        fee_income = None
        if fee_account is not None:
            fee_income = ledger_service.create_entry(
                session,
                entry_type=ledger_service.FEE_INCOME,
                bucket=ledger_service.AVAILABLE,
                amount=fee,
                system_account_id=fee_account.id,
                **common,
            )
        credit = debit = None
        if payer_account is not None:
            credit = ledger_service.create_entry(
                session,
                entry_type=ledger_service.COMMISSION,
                bucket=ledger_service.AVAILABLE,
                amount=commission,
                wallet_id=agent_wallet_id,
                **common,
            )
            debit = ledger_service.create_entry(
                session,
                entry_type=ledger_service.COMMISSION,
                bucket=ledger_service.AVAILABLE,
                amount=-commission,
                system_account_id=payer_account.id,
                **common,
            )
    return SettlementResult(
        charge=charge,
        fee_income=fee_income,
        commission_credit=credit,
        commission_debit=debit,
    )


def _wallet_id_of_user(session: Session, user_id: int) -> int:
    wallet_id = session.scalars(
        select(Wallet.id).where(Wallet.user_id == user_id)
    ).first()
    if wallet_id is None:
        raise WalletNotFound(f"user {user_id} has no wallet")
    return wallet_id
