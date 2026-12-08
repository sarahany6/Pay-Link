
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.schemas.refund import (
    RefundApproveRequest,
    RefundCreateRequest,
    RefundCreditRequest,
    RefundCreditResponse,
    RefundRejectRequest,
    RefundResponse,
)
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateRefundRequest,
    InvalidAmount,
    InvalidRefund,
    RefundAlreadyDecided,
    RefundDecisionNotAllowed,
    RefundNotApproved,
    RefundNotFound,
    WalletNotFound,
)
from app.modules.accounts_wallet.services.refund_service import (
    approve_refund,
    credit_refund,
    reject_refund,
    request_refund,
)
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

router = APIRouter(prefix="/refunds", tags=["Refunds"])

DBSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[object, Depends(get_current_user)]


def _rollback_and_raise(
    db: Session,
    status_code: int,
    detail: str,
):
    db.rollback()
    raise HTTPException(
        status_code=status_code,
        detail=detail,
    )


def _refund_response(refund) -> RefundResponse:
    return RefundResponse.model_validate(
        refund,
        from_attributes=True,
    )


@router.post(
    "/request",
    response_model=RefundResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_refund_request(
    request: RefundCreateRequest,
    db: DBSession,
    current_user: CurrentUser,
):
    if current_user.role != "Customer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customers can request refunds.",
        )

    try:
        refund = request_refund(
            db,
            payment_id=request.payment_id,
            customer_id=current_user.id,
            amount=request.amount,
            reason=request.reason,
        )

        db.commit()

        return _refund_response(refund)

    except WalletNotFound:
        _rollback_and_raise(
            db,
            status.HTTP_404_NOT_FOUND,
            "Customer wallet not found.",
        )

    except DuplicateRefundRequest:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "An active refund request already exists for this payment.",
        )

    except InvalidAmount as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            str(exc),
        )

    except InvalidRefund as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            str(exc),
        )

    except IntegrityError:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "Refund request conflicts with existing data.",
        )


@router.post(
    "/approve",
    response_model=RefundResponse,
)
def approve_refund_request(
    request: RefundApproveRequest,
    db: DBSession,
    current_user: CurrentUser,
):
    if current_user.role != "SupportEmployee":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only support employees can approve refunds.",
        )

    try:
        refund = approve_refund(
            db,
            refund_id=request.refund_id,
            decided_by_user_id=current_user.id,
            decision_reason=request.decision_reason,
        )

        db.commit()

        return _refund_response(refund)

    except RefundNotFound:
        _rollback_and_raise(
            db,
            status.HTTP_404_NOT_FOUND,
            "Refund not found.",
        )

    except RefundAlreadyDecided:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "This refund has already been decided.",
        )

    except RefundDecisionNotAllowed:
        _rollback_and_raise(
            db,
            status.HTTP_403_FORBIDDEN,
            "This support employee is not allowed to decide this refund.",
        )

    except InvalidRefund as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            str(exc),
        )

    except IntegrityError:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "Refund approval conflicts with existing data.",
        )


@router.post(
    "/reject",
    response_model=RefundResponse,
)
def reject_refund_request(
    request: RefundRejectRequest,
    db: DBSession,
    current_user: CurrentUser,
):
    if current_user.role != "SupportEmployee":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only support employees can reject refunds.",
        )

    try:
        refund = reject_refund(
            db,
            refund_id=request.refund_id,
            decided_by_user_id=current_user.id,
            decision_reason=request.decision_reason,
        )

        db.commit()

        return _refund_response(refund)

    except RefundNotFound:
        _rollback_and_raise(
            db,
            status.HTTP_404_NOT_FOUND,
            "Refund not found.",
        )

    except RefundAlreadyDecided:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "This refund has already been decided.",
        )

    except RefundDecisionNotAllowed:
        _rollback_and_raise(
            db,
            status.HTTP_403_FORBIDDEN,
            "This support employee is not allowed to decide this refund.",
        )

    except InvalidRefund as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            str(exc),
        )

    except IntegrityError:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "Refund rejection conflicts with existing data.",
        )


@router.post(
    "/credit",
    response_model=RefundCreditResponse,
)
def credit_refund_to_wallet(
    request: RefundCreditRequest,
    db: DBSession,
    current_user: CurrentUser,
):
    if current_user.role != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can credit refunds.",
        )

    try:
        result = credit_refund(
            db,
            refund_id=request.refund_id,
            who=request.who,
            why=request.why,
            performed_by_user_id=current_user.id,
        )

        response = RefundCreditResponse(
            refund=_refund_response(result.refund),
            entry=result.entry,
            created=result.created,
        )

        db.commit()

        return response

    except RefundNotFound:
        _rollback_and_raise(
            db,
            status.HTTP_404_NOT_FOUND,
            "Refund not found.",
        )

    except WalletNotFound:
        _rollback_and_raise(
            db,
            status.HTTP_404_NOT_FOUND,
            "Customer wallet not found.",
        )

    except RefundNotApproved:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "Only approved refunds can be credited.",
        )

    except InvalidRefund as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            str(exc),
        )

    except InvalidAmount as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            str(exc),
        )

    except IntegrityError:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "Refund credit conflicts with existing data.",
        )
