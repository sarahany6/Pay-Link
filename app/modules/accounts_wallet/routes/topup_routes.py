from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models.user import User
from app.modules.accounts_wallet.schemas.topup import (
    TopUpEntryResponse,
    TopUpRequest,
    TopUpResponse,
)
from app.modules.accounts_wallet.services.exceptions import (
    AccountBlocked,
    IdempotencyConflict,
    InvalidAgent,
    InvalidAmount,
    InvalidTopUp,
    WalletNotFound,
)
from app.modules.accounts_wallet.services.topup_service import top_up
from app.modules.accounts_wallet.services.wallet_service import get_wallet
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

router = APIRouter(prefix="/wallets", tags=["Wallets"])

DBSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def _rollback_and_raise(
    db: Session,
    status_code: int,
    detail: str,
) -> None:
    """Rollback the transaction and raise an HTTP error."""
    db.rollback()
    raise HTTPException(
        status_code=status_code,
        detail=detail,
    )


@router.post(
    "/top-up",
    response_model=TopUpResponse,
    status_code=status.HTTP_200_OK,
)
def top_up_wallet(
    request: TopUpRequest,
    db: DBSession,
    current_user: CurrentUser,
) -> TopUpResponse:
    """Top up a wallet using SimulatedCard or AgentCash."""

    # Validate the caller's role and the permitted top-up method.
    if current_user.role == "Customer":
        if request.method != "SimulatedCard":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Customers can only use SimulatedCard",
            )

    elif current_user.role == "Agent":
        if request.method != "AgentCash":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Agents can only use AgentCash",
            )

        if request.agent_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Agents can only perform top-ups under their own identity",
            )

    elif current_user.role != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to perform top-ups",
        )

    # Confirm that the target wallet exists.
    try:
        wallet = get_wallet(db, request.wallet_id)
    except WalletNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found",
        ) from None

    # Customers may only top up their own wallets.
    if current_user.role == "Customer" and wallet.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only top up your own wallet",
        )

    # Never trust performed_by_user_id supplied in the request.
    # The authenticated identity is the source of truth.
    try:
        result = top_up(
            db,
            wallet_id=request.wallet_id,
            amount=request.amount,
            method=request.method,
            idempotency_key=request.idempotency_key,
            who=request.who,
            why=request.why,
            agent_id=(
                current_user.id
                if current_user.role == "Agent"
                else request.agent_id
            ),
            performed_by_user_id=current_user.id,
        )

        response = TopUpResponse(
            entry=TopUpEntryResponse.model_validate(
                result.entry,
                from_attributes=True,
            ),
            created=result.created,
        )

        db.commit()
        return response

    except AccountBlocked:
        _rollback_and_raise(
            db,
            status.HTTP_403_FORBIDDEN,
            "The wallet owner is blocked",
        )

    except WalletNotFound:
        _rollback_and_raise(
            db,
            status.HTTP_404_NOT_FOUND,
            "Wallet or agent wallet not found",
        )

    except IdempotencyConflict:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "This idempotency key was already used for a different top-up request",
        )

    except InvalidAgent as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            str(exc),
        )

    except InvalidTopUp as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            str(exc),
        )

    except InvalidAmount as exc:
        _rollback_and_raise(
            db,
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            str(exc),
        )

    except IntegrityError:
        _rollback_and_raise(
            db,
            status.HTTP_409_CONFLICT,
            "Top-up could not be completed because of a database conflict",
        )
