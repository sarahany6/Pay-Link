
"""Wallet balance and financial operation routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models.user import User
from app.modules.accounts_wallet.schemas.wallet import (
    HoldRequest,
    HoldResponse,
    ReleaseRequest,
    ReleaseResponse,
    SettleRequest,
    SettleResponse,
    WalletBalanceResponse,
)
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
from app.modules.accounts_wallet.services.wallet_service import (
    get_wallet,
    get_wallet_balances,
    hold_funds,
    release_funds,
    settle_funds,
)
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
    """Roll back the current transaction and raise an HTTP error."""
    db.rollback()
    raise HTTPException(
        status_code=status_code,
        detail=detail,
    )


def _require_admin(current_user: User) -> None:
    """Allow financial operations to admins only."""
    if current_user.role != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can perform wallet operations",
        )


@router.get(
    "/{wallet_id}/balance",
    response_model=WalletBalanceResponse,
)
def get_wallet_balance_endpoint(
    wallet_id: int,
    db: DBSession,
    current_user: CurrentUser,
) -> WalletBalanceResponse:
    """Return a wallet balance to its owner or an admin."""

    try:
        wallet = get_wallet(db, wallet_id)
    except WalletNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found",
        ) from None

    if current_user.role == "Customer":
        if wallet.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You cannot access another user's wallet",
            )

    elif current_user.role != "Admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to view wallet balances",
        )

    try:
        balances = get_wallet_balances(db, wallet_id)
        return WalletBalanceResponse(
            wallet_id=wallet_id,
            currency=wallet.currency,
            available_balance=balances.available,
            held_balance=balances.held,
        )

    except WalletNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Wallet not found",
        ) from None


@router.post(
    "/hold",
    response_model=HoldResponse,
)
def hold_wallet_funds(
    payload: HoldRequest,
    db: DBSession,
    current_user: CurrentUser,
) -> HoldResponse:
    """Move available wallet funds into held funds."""

    _require_admin(current_user)

    try:
        result = hold_funds(
            db,
            wallet_id=payload.wallet_id,
            payment_id=payload.payment_id,
            amount=payload.amount,
            who=payload.who,
            why=payload.why,
            performed_by_user_id=current_user.id,
        )

        response = HoldResponse(
            available_entry=result.available_entry,
            held_entry=result.held_entry,
        )

        db.commit()
        return response

    except WalletNotFound:
        _rollback_and_raise(db, 404, "Wallet not found")
    except AccountBlocked:
        _rollback_and_raise(db, 403, "Account is blocked")
    except HoldAlreadyExists:
        _rollback_and_raise(
            db,
            409,
            "A hold already exists for this payment",
        )
    except InsufficientFunds:
        _rollback_and_raise(db, 409, "Insufficient available funds")
    except InvalidAmount as exc:
        _rollback_and_raise(db, 422, str(exc))
    except IntegrityError:
        _rollback_and_raise(
            db,
            409,
            "The wallet operation conflicts with existing data",
        )


@router.post(
    "/release",
    response_model=ReleaseResponse,
)
def release_wallet_funds(
    payload: ReleaseRequest,
    db: DBSession,
    current_user: CurrentUser,
) -> ReleaseResponse:
    """Release held funds back into the available balance."""

    _require_admin(current_user)

    try:
        result = release_funds(
            db,
            wallet_id=payload.wallet_id,
            payment_id=payload.payment_id,
            who=payload.who,
            why=payload.why,
            performed_by_user_id=current_user.id,
        )

        response = ReleaseResponse(
            available_entry=result.available_entry,
            held_entry=result.held_entry,
        )

        db.commit()
        return response

    except WalletNotFound:
        _rollback_and_raise(db, 404, "Wallet not found")
    except HoldNotFound:
        _rollback_and_raise(
            db,
            404,
            "No hold was found for this payment",
        )
    except HoldAlreadyResolved:
        _rollback_and_raise(
            db,
            409,
            "This hold has already been resolved",
        )
    except InvalidAmount as exc:
        _rollback_and_raise(db, 422, str(exc))
    except IntegrityError:
        _rollback_and_raise(
            db,
            409,
            "The wallet operation conflicts with existing data",
        )


@router.post(
    "/settle",
    response_model=SettleResponse,
)
def settle_wallet_funds(
    payload: SettleRequest,
    db: DBSession,
    current_user: CurrentUser,
) -> SettleResponse:
    """Settle held funds and distribute fees and commissions."""

    _require_admin(current_user)

    try:
        result = settle_funds(
            db,
            wallet_id=payload.wallet_id,
            payment_id=payload.payment_id,
            bill_amount=payload.bill_amount,
            fee=payload.fee,
            agent_id=payload.agent_id,
            commission=payload.commission,
            who=payload.who,
            why=payload.why,
            performed_by_user_id=current_user.id,
        )

        response = SettleResponse(
            charge=result.charge,
            fee_income=result.fee_income,
            commission_credit=result.commission_credit,
            commission_debit=result.commission_debit,
        )

        db.commit()
        return response

    except WalletNotFound:
        _rollback_and_raise(db, 404, "Wallet not found")
    except HoldNotFound:
        _rollback_and_raise(
            db,
            404,
            "No hold was found for this payment",
        )
    except HoldAlreadyResolved:
        _rollback_and_raise(
            db,
            409,
            "This hold has already been resolved",
        )
    except SettlementAmountMismatch:
        _rollback_and_raise(
            db,
            409,
            "Settlement amounts do not match the held amount",
        )
    except InvalidAgent:
        _rollback_and_raise(db, 422, "Invalid agent")
    except SystemAccountNotFound:
        _rollback_and_raise(
            db,
            500,
            "Required system account was not found",
        )
    except InvalidAmount as exc:
        _rollback_and_raise(db, 422, str(exc))
    except IntegrityError:
        _rollback_and_raise(
            db,
            409,
            "The wallet operation conflicts with existing data",
        )
