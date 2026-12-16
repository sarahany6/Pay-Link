"""Biller catalog API: the active billers and their services, for any logged-in user.

Read only. The routes translate HTTP to the catalog's read functions
(queries.py) and back. Status codes: 200, 404 unknown or inactive biller,
422 a biller id below 1, 401 no token.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import User
from app.modules.biller_catalog.queries import (
    get_biller,
    list_active_billers,
    list_active_services,
)
from app.modules.biller_catalog.schemas.catalog import BillerResponse, ServiceResponse
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

router = APIRouter(prefix="/billers", tags=["Biller Catalog"])

DBSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
BillerId = Annotated[int, Path(gt=0, description="The biller's id.")]

BILLER_NOT_FOUND = "Biller not found"
UNAUTHENTICATED = {401: {"description": "No valid token."}}


@router.get(
    "",
    response_model=list[BillerResponse],
    summary="List the active billers",
    responses={**UNAUTHENTICATED},
)
def list_billers(db: DBSession, user: CurrentUser) -> list[BillerResponse]:
    """The billers a payment can be made to now, sorted by name."""
    return [
        BillerResponse(id=biller.id, name=biller.name) for biller in list_active_billers(db)
    ]


@router.get(
    "/{biller_id}/services",
    response_model=list[ServiceResponse],
    summary="List a biller's active services and their required inputs",
    responses={
        **UNAUTHENTICATED,
        404: {"description": "No such biller, or it is switched off."},
    },
)
def list_services(biller_id: BillerId, db: DBSession, user: CurrentUser) -> list[ServiceResponse]:
    """The services of an active biller, sorted by name.

    required_fields are the customer_inputs keys POST /payments/inquiry needs.
    A switched-off biller gets the same 404 as an unknown one.
    """
    biller = get_biller(db, biller_id)
    if biller is None or not biller.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, BILLER_NOT_FOUND)
    return [
        ServiceResponse(
            id=service.id,
            name=service.name,
            min_amount=service.min_amount,
            max_amount=service.max_amount,
            required_fields=list(service.required_fields),
        )
        for service in list_active_services(db, biller_id)
    ]
