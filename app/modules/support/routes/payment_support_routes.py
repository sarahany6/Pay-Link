"""Read-only Support payment search routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models.user import User
from app.modules.support.schemas.payment_search import (
    PaymentSearchResponse,
    PaymentStateChangeResponse,
)
from app.modules.support.services.exceptions import (
    InvalidSupportEmployee,
    PaymentNotFound,
)
from app.modules.support.services.payment_search_service import (
    get_payment_by_reference,
)
from app.shared.auth.dependencies import require_role
from app.shared.database.dependencies import get_db

SUPPORT_ROLE = "SupportEmployee"
MAX_REFERENCE_LENGTH = 40

router = APIRouter(
    prefix="/support/payments",
    tags=["Support - Payment Search"],
)

DBSession = Annotated[Session, Depends(get_db)]
SupportActor = Annotated[User, Depends(require_role(SUPPORT_ROLE))]
PaymentReference = Annotated[
    str,
    Path(
        min_length=1,
        max_length=MAX_REFERENCE_LENGTH,
        description="Exact payment reference.",
    ),
]


@router.get(
    "/{reference}",
    response_model=PaymentSearchResponse,
    summary="Search for a payment and view its state history",
)
def search_payment(
    reference: PaymentReference,
    db: DBSession,
    actor: SupportActor,
) -> PaymentSearchResponse:
    """Return payment details and its complete state history."""
    try:
        payment, history = get_payment_by_reference(
            db,
            actor=actor,
            reference=reference,
        )
    except InvalidSupportEmployee as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an active support employee can search payments.",
        ) from exc
    except PaymentNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return PaymentSearchResponse(
        id=payment.id,
        reference=payment.reference,
        customer_id=payment.customer_id,
        agent_id=payment.agent_id,
        biller_service_id=payment.biller_service_id,
        bill_amount=payment.bill_amount,
        fee=payment.fee,
        total_amount=payment.bill_amount + payment.fee,
        state=payment.state,
        status_reason=payment.status_reason,
        biller_reference=payment.biller_reference,
        created_at=payment.created_at,
        state_history=[
            PaymentStateChangeResponse.model_validate(change)
            for change in history
        ],
    )
