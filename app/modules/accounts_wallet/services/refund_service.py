"""Refunds: request, approve, reject, and credit the wallet (retry-safe).

Life cycle (ERD): Requested -> Approved or Rejected. Approving does NOT credit
the wallet. Crediting is a separate step so that if it fails the refund stays
Approved with credit_ledger_entry_id NULL ("credit pending retry") and
credit_refund can simply be called again. The payment itself stays Completed.

Duplicate protection:
- one active (Requested or Approved) refund per payment;
- credit_refund locks the refund row (SELECT ... FOR UPDATE) and returns the
  existing credit if there is one, so a retry never credits twice;
- refunds.credit_ledger_entry_id is UNIQUE, the database backstop.

Not done here (the payments module checks them before calling): that the
payment is Completed, belongs to the customer, and that `amount` is within
what was paid.

Transaction ownership: these functions only flush; the caller commits.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models import LedgerEntry, Refund, User, Wallet
from app.modules.accounts_wallet.services import ledger_service
from app.modules.accounts_wallet.services.audit_service import record_audit
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateRefundRequest,
    InvalidRefund,
    RefundAlreadyDecided,
    RefundDecisionNotAllowed,
    RefundNotApproved,
    RefundNotFound,
    WalletNotFound,
)
from app.modules.accounts_wallet.services.wallet_service import _money, lock_wallets

REQUESTED = "Requested"
APPROVED = "Approved"
REJECTED = "Rejected"
SUPPORT_ROLE = "SupportEmployee"
CUSTOMER_ROLE = "Customer"
ACTIVE_STATUS = "Active"
MAX_TEXT = 255  # refunds.reason / decision_reason VARCHAR(255)


@dataclass(frozen=True)
class RefundCreditResult:
    refund: Refund
    entry: LedgerEntry
    created: bool  # False: the refund was already credited (a retry)


def _text(name: str, value: str | None, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise InvalidRefund(f"{name} is required")
        return None
    if not isinstance(value, str):
        raise InvalidRefund(f"{name} must be text")
    value = value.strip()
    if not value:
        if required:
            raise InvalidRefund(f"{name} must not be blank")
        return None
    if len(value) > MAX_TEXT:
        raise InvalidRefund(f"{name} must be at most {MAX_TEXT} characters")
    return value


def _lock_refund(session: Session, refund_id: int) -> Refund:
    refund = session.scalars(
        select(Refund)
        .where(Refund.id == refund_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if refund is None:
        raise RefundNotFound(f"refund {refund_id} not found")
    return refund


def get_refund(session: Session, refund_id: int) -> Refund:
    refund = session.get(Refund, refund_id)
    if refund is None:
        raise RefundNotFound(f"refund {refund_id} not found")
    return refund


def _customer_wallet(session: Session, customer_id: int) -> Wallet:
    wallet = session.scalars(
        select(Wallet).where(Wallet.user_id == customer_id)
    ).first()
    if wallet is None:
        raise WalletNotFound(f"user {customer_id} has no wallet")
    return wallet


def request_refund(
    session: Session,
    *,
    payment_id: int,
    customer_id: int,
    amount: Decimal,
    reason: str,
    requested_at: datetime | None = None,
) -> Refund:
    """Create a refund request (status Requested).

    Raises InvalidAmount, InvalidRefund, WalletNotFound and
    DuplicateRefundRequest (the payment already has a Requested or Approved
    refund; a Rejected one does not block a new request).
    """
    amount = _money("amount", amount)
    reason = _text("reason", reason, required=True)
    if requested_at is None:
        requested_at = datetime.now(UTC)
    elif requested_at.tzinfo is None:
        raise InvalidRefund("requested_at must be timezone-aware")

    customer = session.get(User, customer_id)
    if customer is None or customer.role != CUSTOMER_ROLE:
        raise InvalidRefund(f"user {customer_id} is not a customer")

    # Lock the customer's wallet so two requests for one payment run in turn.
    wallet = _customer_wallet(session, customer_id)
    lock_wallets(session, {wallet.id})

    active = session.scalars(
        select(Refund.id).where(
            Refund.payment_id == payment_id,
            Refund.status.in_((REQUESTED, APPROVED)),
        )
    ).first()
    if active is not None:
        raise DuplicateRefundRequest(
            f"payment {payment_id} already has an active refund ({active})"
        )

    refund = Refund(
        payment_id=payment_id,
        customer_id=customer_id,
        amount=amount,
        status=REQUESTED,
        reason=reason,
        requested_at=requested_at,
    )
    session.add(refund)
    session.flush()
    return refund


def _decide(
    session: Session,
    *,
    refund_id: int,
    decided_by_user_id: int,
    decision: str,
    decision_reason: str | None,
    action: str,
    decided_at: datetime | None,
) -> Refund:
    refund = _lock_refund(session, refund_id)
    decider = session.get(User, decided_by_user_id, populate_existing=True)
    if (
        decider is None
        or decider.role != SUPPORT_ROLE
        or decider.status != ACTIVE_STATUS
    ):
        raise RefundDecisionNotAllowed(
            "only an active SupportEmployee can approve or reject a refund"
        )
    if refund.status != REQUESTED:
        raise RefundAlreadyDecided(f"refund {refund_id} is already {refund.status}")

    with session.begin_nested():
        record_audit(
            session,
            action=action,
            who=f"support:{decided_by_user_id}",
            why=decision_reason or f"refund {decision.lower()}",
            performed_by_user_id=decided_by_user_id,
            payment_id=refund.payment_id,
        )
        refund.status = decision
        refund.decided_by_user_id = decided_by_user_id
        refund.decided_at = decided_at or datetime.now(UTC)
        refund.decision_reason = decision_reason
        session.flush()
    return refund


def approve_refund(
    session: Session,
    *,
    refund_id: int,
    decided_by_user_id: int,
    decision_reason: str | None = None,
    decided_at: datetime | None = None,
) -> Refund:
    """Mark a Requested refund Approved. The wallet is NOT credited yet:
    call credit_refund next (and again if it fails)."""
    decision_reason = _text("decision_reason", decision_reason, required=False)
    return _decide(
        session,
        refund_id=refund_id,
        decided_by_user_id=decided_by_user_id,
        decision=APPROVED,
        decision_reason=decision_reason,
        action="ApproveRefund",
        decided_at=decided_at,
    )


def reject_refund(
    session: Session,
    *,
    refund_id: int,
    decided_by_user_id: int,
    decision_reason: str,
    decided_at: datetime | None = None,
) -> Refund:
    """Mark a Requested refund Rejected. A reason is required."""
    decision_reason = _text("decision_reason", decision_reason, required=True)
    return _decide(
        session,
        refund_id=refund_id,
        decided_by_user_id=decided_by_user_id,
        decision=REJECTED,
        decision_reason=decision_reason,
        action="RejectRefund",
        decided_at=decided_at,
    )


def credit_refund(
    session: Session,
    *,
    refund_id: int,
    who: str,
    why: str,
    performed_by_user_id: int | None = None,
) -> RefundCreditResult:
    """Credit an Approved refund to the customer's Available balance, once.

    Safe to call again after a failure: if the credit already exists it is
    returned with created=False and nothing is written. If writing fails, the
    savepoint undoes the audit record and the ledger row, so the refund stays
    Approved with no credit entry and can be retried.

    Raises RefundNotFound, RefundNotApproved and WalletNotFound.
    """
    refund = _lock_refund(session, refund_id)
    if refund.status != APPROVED:
        raise RefundNotApproved(f"refund {refund_id} is {refund.status}, not Approved")

    if refund.credit_ledger_entry_id is not None:
        entry = session.get(LedgerEntry, refund.credit_ledger_entry_id)
        return RefundCreditResult(refund=refund, entry=entry, created=False)

    wallet = _customer_wallet(session, refund.customer_id)
    lock_wallets(session, {wallet.id})

    with session.begin_nested():
        audit = record_audit(
            session,
            action="CreditRefund",
            who=who,
            why=why,
            performed_by_user_id=performed_by_user_id,
            payment_id=refund.payment_id,
        )
        entry = ledger_service.create_entry(
            session,
            audit_record_id=audit.id,
            entry_type=ledger_service.REFUND_CREDIT,
            bucket=ledger_service.AVAILABLE,
            amount=refund.amount,
            wallet_id=wallet.id,
            payment_id=refund.payment_id,
        )
        refund.credit_ledger_entry_id = entry.id
        session.flush()
    return RefundCreditResult(refund=refund, entry=entry, created=True)

