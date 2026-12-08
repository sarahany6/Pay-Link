"""Top-ups by SimulatedCard or AgentCash, safe to repeat (idempotent).

Idempotency: the caller sends an idempotency_key. The TopUp ledger row stores
it, and the database constraint UNIQUE (wallet_id, idempotency_key) allows one
row per wallet and key. Sending the same key again returns the ORIGINAL result
(created=False) and writes nothing: no second ledger row and no second audit
record, so the balance cannot change twice.

Concurrency: the wallet row is locked (SELECT ... FOR UPDATE) before the key is
looked up, so two simultaneous requests with the same key run one after the
other and the second one finds the first one's row. The unique constraint is
the backstop: if it still fires, only the failed attempt is undone (savepoint)
and the original row is read and returned. The operation is never repeated
blindly.

Same key with a different amount, method or agent raises IdempotencyConflict
(a client bug); it never returns a result that does not match the request.

Transaction ownership: this service only flushes; the caller commits.
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import LedgerEntry, User
from app.modules.accounts_wallet.services import ledger_service
from app.modules.accounts_wallet.services.audit_service import record_audit
from app.modules.accounts_wallet.services.exceptions import (
    AccountBlocked,
    DuplicateIdempotencyKey,
    IdempotencyConflict,
    InvalidAgent,
    InvalidTopUp,
)
from app.modules.accounts_wallet.services.wallet_service import (
    AGENT_ROLE,
    BLOCKED_STATUS,
    _money,
    lock_wallets,
)

ACTIVE_STATUS = "Active"


@dataclass(frozen=True)
class TopUpResult:
    entry: LedgerEntry
    created: bool  # False: this was a repeat; entry is the original top-up


def _same_request(
    entry: LedgerEntry, amount: Decimal, method: str, agent_id: int | None
) -> bool:
    return (
        entry.amount == amount
        and entry.top_up_method == method
        and entry.agent_id == agent_id
    )


def _replay(
    entry: LedgerEntry, key: str, amount: Decimal, method: str, agent_id: int | None
) -> TopUpResult:
    if not _same_request(entry, amount, method, agent_id):
        raise IdempotencyConflict(
            f"idempotency_key {key!r} was already used for a different top-up"
        )
    return TopUpResult(entry=entry, created=False)


def top_up(
    session: Session,
    *,
    wallet_id: int,
    amount: Decimal,
    method: str,
    idempotency_key: str,
    who: str,
    why: str,
    agent_id: int | None = None,
    performed_by_user_id: int | None = None,
) -> TopUpResult:
    """Add `amount` to the wallet's Available balance.

    method: "SimulatedCard" (no agent) or "AgentCash" (agent_id required).
    Returns TopUpResult(entry, created); created=False on a repeat.

    Raises InvalidAmount, InvalidTopUp, InvalidAgent, WalletNotFound,
    AccountBlocked (owner is Blocked) and IdempotencyConflict.
    """
    key = ledger_service.clean_idempotency_key(idempotency_key)
    amount = _money("amount", amount)
    if method not in ledger_service.TOP_UP_METHODS:
        raise InvalidTopUp(f"unknown top-up method: {method!r}")
    if method == ledger_service.AGENT_CASH and agent_id is None:
        raise InvalidTopUp("agent_id is required for AgentCash")
    if method == ledger_service.SIMULATED_CARD and agent_id is not None:
        raise InvalidTopUp("agent_id is only allowed for AgentCash")

    wallet = lock_wallets(session, {wallet_id})[wallet_id]

    # A repeat gets the original result, before any other check.
    existing = ledger_service.find_entry_by_key(session, wallet_id, key)
    if existing is not None:
        return _replay(existing, key, amount, method, agent_id)

    owner = session.get(User, wallet.user_id, populate_existing=True)
    if owner is None or owner.status == BLOCKED_STATUS:
        raise AccountBlocked(f"the owner of wallet {wallet_id} is blocked")

    if agent_id is not None:
        agent = session.get(User, agent_id, populate_existing=True)
        if agent is None or agent.role != AGENT_ROLE:
            raise InvalidAgent(f"user {agent_id} is not an agent")
        if agent.status != ACTIVE_STATUS:
            raise InvalidAgent(f"agent {agent_id} is not active")

    try:
        with session.begin_nested():
            audit = record_audit(
                session,
                action="TopUp",
                who=who,
                why=why,
                performed_by_user_id=performed_by_user_id,
            )
            entry = ledger_service.create_entry(
                session,
                audit_record_id=audit.id,
                entry_type=ledger_service.TOP_UP,
                bucket=ledger_service.AVAILABLE,
                amount=amount,
                wallet_id=wallet_id,
                agent_id=agent_id,
                top_up_method=method,
                idempotency_key=key,
            )
    except DuplicateIdempotencyKey:
        # The savepoint undid this attempt (including its audit record).
        # Read the original and return it; never repeat the operation.
        original = ledger_service.find_entry_by_key(session, wallet_id, key)
        if original is None:  # pragma: no cover - the constraint says it exists
            raise
        return _replay(original, key, amount, method, agent_id)
    return TopUpResult(entry=entry, created=True)

