"""Support account management routes: block and unblock Customer/Agent accounts.

Both endpoints require an authenticated, active SupportEmployee (the existing
require_role dependency, which builds on get_current_user). The actor is
always the authenticated user, never a value from the request. The target
account id comes from the URL path.

Business rules live in account_management_service. This module only:
- checks the caller's role (require_role);
- calls the service;
- commits after success, or rolls back and maps service errors to HTTP codes.

HTTP status mapping:
    InvalidSupportEmployee -> 403    TargetUserNotFound -> 404
    InvalidTargetRole      -> 403    AccountAlreadyBlocked / AccountNotBlocked -> 409
    InvalidBlockData       -> 422
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.modules.accounts_wallet.models.user import User
from app.modules.support.schemas.account_status import (
    AccountStatusResponse,
    BlockAccountRequest,
    UnblockAccountRequest,
)
from app.modules.support.services.account_management_service import (
    block_account,
    unblock_account,
)
from app.modules.support.services.exceptions import (
    AccountAlreadyBlocked,
    AccountNotBlocked,
    InvalidBlockData,
    InvalidSupportEmployee,
    InvalidTargetRole,
    SupportModuleError,
    TargetUserNotFound,
)
from app.shared.auth.dependencies import require_role
from app.shared.database.dependencies import get_db

SUPPORT_ROLE = "SupportEmployee"
MAX_ID = 2**63 - 1  # users.id BIGINT

router = APIRouter(
    prefix="/support/accounts",
    tags=["Support - Account Management"],
)

DBSession = Annotated[Session, Depends(get_db)]
SupportActor = Annotated[User, Depends(require_role(SUPPORT_ROLE))]
TargetUserId = Annotated[
    int,
    Path(gt=0, le=MAX_ID, description="Id of the Customer or Agent account."),
]

# Checked in order; the first matching class decides the status code.
_STATUS_BY_ERROR = (
    (InvalidSupportEmployee, status.HTTP_403_FORBIDDEN),
    (TargetUserNotFound, status.HTTP_404_NOT_FOUND),
    (InvalidTargetRole, status.HTTP_403_FORBIDDEN),
    (AccountAlreadyBlocked, status.HTTP_409_CONFLICT),
    (AccountNotBlocked, status.HTTP_409_CONFLICT),
    (InvalidBlockData, status.HTTP_422_UNPROCESSABLE_CONTENT),
)


def _http_error(exc: SupportModuleError) -> HTTPException:
    """Translate a service error into the matching HTTP error."""
    if isinstance(exc, InvalidSupportEmployee):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an active support employee can manage accounts.",
        )

    for error_type, status_code in _STATUS_BY_ERROR:
        if isinstance(exc, error_type):
            return HTTPException(status_code=status_code, detail=str(exc))

    # A support error this module does not know about: hide the details.
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Account could not be updated.",
    )


@router.post(
    "/{user_id}/block",
    response_model=AccountStatusResponse,
    summary="Block a Customer or Agent account",
)
def block_account_endpoint(
    user_id: TargetUserId,
    request: BlockAccountRequest,
    db: DBSession,
    actor: SupportActor,
):
    """Block the account until `blocked_until`, with a reason."""
    try:
        user = block_account(
            db,
            actor=actor,
            target_user_id=user_id,
            reason=request.reason,
            blocked_until=request.blocked_until,
        )
        response = AccountStatusResponse.model_validate(user)
        db.commit()
        return response
    except SupportModuleError as exc:
        db.rollback()
        raise _http_error(exc) from exc


@router.post(
    "/{user_id}/unblock",
    response_model=AccountStatusResponse,
    summary="Unblock a Customer or Agent account",
)
def unblock_account_endpoint(
    user_id: TargetUserId,
    db: DBSession,
    actor: SupportActor,
    request: UnblockAccountRequest | None = None,
):
    """Unblock the account. The body is optional; any field in it is rejected."""
    try:
        user = unblock_account(
            db,
            actor=actor,
            target_user_id=user_id,
        )
        response = AccountStatusResponse.model_validate(user)
        db.commit()
        return response
    except SupportModuleError as exc:
        db.rollback()
        raise _http_error(exc) from exc
