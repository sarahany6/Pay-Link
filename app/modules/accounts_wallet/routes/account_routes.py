"""Account routes: customer registration and account-related endpoints.

This module handles HTTP requests related to customer accounts.
Business logic is delegated to the account and wallet services.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.schemas.account import (
    CustomerRegistrationResponse,
    RegisterCustomerRequest,
)
from app.modules.accounts_wallet.schemas.wallet import WalletBalanceResponse
from app.modules.accounts_wallet.services.account_service import (
    register_customer,
)
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateUser,
    InvalidUserData,
    VerificationLevelNotFound,
    WalletNotFound,
)
from app.modules.accounts_wallet.services.wallet_service import (
    get_wallet_balances,
)
from app.shared.database.dependencies import get_db

# Create the router responsible for account endpoints.
router = APIRouter(
    prefix="/accounts",
    tags=["Accounts"],
)


@router.post(
    "/register",
    response_model=CustomerRegistrationResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_customer_endpoint(
    request: RegisterCustomerRequest,
    db: Annotated[Session, Depends(get_db)],
):
    """Register a new customer and return the account and wallet details."""

    try:
        # Register the customer and create the wallet.
        registration = register_customer(
            db,
            full_name=request.full_name,
            phone_number=request.phone_number,
            email=request.email,
            password=request.password,
        )

        # Calculate the initial wallet balances from the ledger.
        balances = get_wallet_balances(
            db,
            registration.wallet.id,
        )

        # Build the wallet response using the wallet and ledger data.
        wallet_response = WalletBalanceResponse(
            wallet_id=registration.wallet.id,
            currency=registration.wallet.currency,
            available_balance=balances.available,
            held_balance=balances.held,
        )

        # Build the customer registration response.
        response = CustomerRegistrationResponse(
            user_id=registration.user.id,
            full_name=registration.user.full_name,
            phone_number=registration.user.phone_number,
            email=registration.user.email,
            verification_level=registration.user.verification_level.name,
            wallet=wallet_response,
        )

        # Commit the registration after all response data is prepared.
        db.commit()

        return response

    except DuplicateUser as exc:
        # Return 409 when the phone number or email is already registered.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    except InvalidUserData as exc:
        # Return 400 when customer data is invalid.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    except VerificationLevelNotFound as exc:
        # Return 500 when the Basic verification level is not configured.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Required verification level is not configured",
        ) from exc

    except WalletNotFound as exc:
        # Roll back if the newly created wallet cannot be retrieved.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer wallet could not be initialized",
        ) from exc

    except IntegrityError as exc:
        # Roll back unexpected database constraint violations.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Registration could not be completed",
        ) from exc
