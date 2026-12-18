"""Authentication routes for Accounts and Wallet users."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.services.auth_service import authenticate_user
from app.modules.accounts_wallet.services.exceptions import (
    AuthAccountBlocked,
    InvalidCredentials,
)
from app.shared.auth.jwt import create_access_token
from app.shared.database.dependencies import get_db

router = APIRouter(prefix="/auth", tags=["Authentication"])


class TokenResponse(BaseModel):
    """Bearer access token returned after successful login."""

    access_token: str
    token_type: str


@router.post("/login", response_model=TokenResponse)
def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[Session, Depends(get_db)],
) -> TokenResponse:
    """Authenticate a user and return a bearer access token."""
    try:
        user = authenticate_user(db, form.username, form.password)
    except InvalidCredentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except AuthAccountBlocked as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from None

    return TokenResponse(
        access_token=create_access_token(user.id),
        token_type="bearer",
    )
