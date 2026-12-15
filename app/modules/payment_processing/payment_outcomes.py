"""Payment outcomes: what happens when the biller's final answer arrives.

complete_payment: SentToBiller or Unknown -> Completed, the hold is settled
                  (Charge, FeeIncome, agent Commission) by the wallet, and the
                  commissions row is stored by the Fees and Commissions module.
fail_payment:     SentToBiller or Unknown -> Failed, the hold is released by
                  the wallet, then Failed -> Refunded.

The answer can come from a biller call, a TopUpNet callback, the re-query
scheduler or nightly reconciliation, so the same outcome can arrive twice, or
a success and a failure can arrive for the same payment. The rule is: the
first event wins. Each function:
  1. locks the payment row (SELECT ... FOR UPDATE) before anything else, so a
     second event for the same payment waits here until the first commits;
  2. checks that the move is allowed from the state it then sees; a late or
     duplicate event raises InvalidTransition before anything is written;
  3. moves the money through the wallet's public functions only, stores the
     commission through the Fees and Commissions package interface only, and
     changes the state with transition() (one history row per state change).

Step 3 runs inside one SAVEPOINT, so if anything fails half-way the money
and the state changes are undone together. Like every service here, nothing
is committed: the caller commits or rolls back.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from app.modules.accounts_wallet.services import (
    get_wallet_for_user,
    release_funds,
    settle_funds,
)
from app.modules.fees_commissions import (
    Commission,
    calculate_commission,
    record_commission,
)
from app.modules.payment_processing.exceptions import PaymentNotFound
from app.modules.payment_processing.models import Payment
from app.modules.payment_processing.payment_service import (
    require_status_reason,
    transition,
)
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.state import state_for
from app.modules.payment_processing.state.states import Completed, Failed, Refunded

if TYPE_CHECKING:
    from app.modules.accounts_wallet.services.wallet_service import SettlementResult

COMPLETED = Completed.name
FAILED = Failed.name
REFUNDED = Refunded.name
NO_COMMISSION = Decimal("0.00")
SETTLED_WHY = "biller confirmed the payment"  # audit "why" when no reason is given
RELEASED_WHY = "hold released to the wallet"  # history reason of Failed -> Refunded


@dataclass(frozen=True)
class CompletionResult:
    payment: Payment
    # the wallet's rows; settlement.commission_credit is the agent's credit row
    # that the commissions row points to (None without a commission)
    settlement: "SettlementResult"
    # the commissions row; None for a customer payment or a commission of 0.00
    commission: Commission | None


def _lock_for_outcome(session: Session, payment_id: int, target_state: str) -> Payment:
    """Lock the payment and check it may move to target_state.

    Raises PaymentNotFound or InvalidTransition before anything is written.
    """
    payment = PaymentRepository(session).get_for_update(payment_id)
    if payment is None:
        raise PaymentNotFound(f"payment {payment_id} not found")
    state_for(payment.state).transition_to(target_state)  # may raise
    return payment


def complete_payment(
    session: Session,
    payment_id: int,
    *,
    trigger_source: str,
    biller_reference: str | None = None,
    reason: str | None = None,
) -> CompletionResult:
    """Mark the payment Completed and settle its hold exactly once.

    The agent commission (40% of the fee, from the Fees and Commissions module)
    applies only to an agent payment whose fee is above 0; a commission that
    rounds to 0.00 writes no Commission ledger rows and no commissions row.
    When a commission is paid, its commissions row points to the agent's
    credit row and is credited at that row's time. reason goes to the history
    row only; biller_reference is stored on the payment when given.

    Raises PaymentNotFound, InvalidTransition (not SentToBiller or Unknown,
    e.g. a duplicate or late event), the wallet's errors and the errors of
    record_commission. Nothing is written when it raises.
    """
    payment = _lock_for_outcome(session, payment_id, COMPLETED)
    wallet = get_wallet_for_user(session, payment.customer_id)
    commission = NO_COMMISSION
    if payment.agent_id is not None and payment.fee > 0:
        commission = calculate_commission(payment.fee)  # may round to 0.00

    with session.begin_nested():
        settlement = settle_funds(
            session,
            wallet_id=wallet.id,
            payment_id=payment.id,
            bill_amount=payment.bill_amount,
            fee=payment.fee,
            who=trigger_source,
            why=reason or SETTLED_WHY,
            agent_id=payment.agent_id if commission > 0 else None,
            commission=commission,
        )
        recorded = None
        credit = settlement.commission_credit
        if credit is not None:  # the wallet paid a commission
            recorded = record_commission(
                session,
                payment_id=payment.id,
                agent_id=payment.agent_id,
                ledger_entry_id=credit.id,
                amount=commission,
                credited_at=credit.created_at,
            )
        payment = transition(
            session, payment.id, COMPLETED, trigger_source=trigger_source, reason=reason
        )
        # set after transition(): its locked re-read would overwrite this change
        if biller_reference is not None:
            payment.biller_reference = biller_reference
            session.flush()
    return CompletionResult(
        payment=payment, settlement=settlement, commission=recorded
    )


def fail_payment(
    session: Session,
    payment_id: int,
    *,
    trigger_source: str,
    reason: str,
) -> Payment:
    """Mark the payment Failed, release its hold once, then mark it Refunded.

    reason is stored as status_reason (kept on Refunded, so the SMS can show
    it) and on the Failed history row. Two history rows are written, one per
    state change.

    Raises InvalidStatusFields (blank or too long reason), PaymentNotFound,
    InvalidTransition (not SentToBiller or Unknown, e.g. a duplicate or late
    event) and the wallet's errors. Nothing is written when it raises.
    """
    require_status_reason(reason)
    payment = _lock_for_outcome(session, payment_id, FAILED)
    wallet = get_wallet_for_user(session, payment.customer_id)

    with session.begin_nested():
        transition(
            session,
            payment.id,
            FAILED,
            trigger_source=trigger_source,
            reason=reason,
            status_reason=reason,
        )
        release_funds(
            session,
            wallet_id=wallet.id,
            payment_id=payment.id,
            who=trigger_source,
            why=reason,
        )
        payment = transition(
            session, payment.id, REFUNDED, trigger_source=trigger_source, reason=RELEASED_WHY
        )
    return payment
