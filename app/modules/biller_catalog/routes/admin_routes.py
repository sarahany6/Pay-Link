"""Admin API: billers, services, fee rules, daily limits, customer upgrade and
daily totals. Admins only (require_role("Admin")).

The routes only translate HTTP to the owning module's functions and back:
the catalog's own catalog_admin.py and daily_totals.py, update_fee_rule
(Fees and Commissions), and upgrade_to_verified / set_daily_limit (Accounts
and Wallet), each through its package's public interface. Those functions
only flush; every writing route then records one audit record (record_audit:
who "admin:<id>", why the request's reason) and commits, so the change and
its audit record are stored together or not at all. A refused write stores
nothing and audits nothing.

Status codes: 200, 201 created, 404 unknown biller / service / fee rule /
level / customer, 409 a name or key already used, or a customer already
verified, 422 bad data (the detail says what) or a missing reason, 401 no
token, 403 not an Admin.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import User
from app.modules.accounts_wallet.services import (
    AlreadyVerified,
    CustomerNotFound,
    InvalidDailyLimit,
    VerificationLevelNotFound,
    record_audit,
    set_daily_limit,
    upgrade_to_verified,
)
from app.modules.biller_catalog.catalog_admin import (
    AdminBiller,
    AdminService,
    create_biller,
    create_service,
    rename_biller,
    set_biller_active,
    set_service_active,
    update_service,
)
from app.modules.biller_catalog.daily_totals import daily_totals
from app.modules.biller_catalog.exceptions import (
    BillerNotFound,
    DuplicateCatalogName,
    InvalidCatalogData,
    ServiceNotFound,
)
from app.modules.biller_catalog.schemas.admin import (
    AdminBillerResponse,
    AdminRequest,
    AdminServiceResponse,
    CreateBillerRequest,
    CreateServiceRequest,
    DailyLimitRequest,
    DailyLimitResponse,
    DailyTotalResponse,
    EditFeeRuleRequest,
    EditServiceRequest,
    FeeRuleResponse,
    RenameBillerRequest,
    VerifiedCustomerResponse,
)
from app.modules.fees_commissions import FeeRuleNotFound, InvalidFeeRule, update_fee_rule
from app.shared.auth.dependencies import require_role
from app.shared.database.dependencies import get_db

ADMIN_ROLE = "Admin"

router = APIRouter(prefix="/admin", tags=["Admin - Catalog, fees and limits"])

DBSession = Annotated[Session, Depends(get_db)]
AdminCaller = Annotated[User, Depends(require_role(ADMIN_ROLE))]
BillerId = Annotated[int, Path(gt=0, description="The biller's id.")]
ServiceId = Annotated[int, Path(gt=0, description="The biller service's id.")]
FeeRuleId = Annotated[int, Path(gt=0, description="The fee rule's id.")]
UserId = Annotated[int, Path(gt=0, description="The customer's user id.")]
LevelName = Annotated[str, Path(max_length=30, description="Basic or Verified.")]

ACCESS = {
    401: {"description": "No valid token."},
    403: {"description": "Only an Admin may call this."},
}
WRITE = {
    **ACCESS,
    404: {"description": "No such row."},
    422: {"description": "Bad data (the detail says what) or a missing reason."},
}
WRITE_UNIQUE = {**WRITE, 409: {"description": "The name or key is already used."}}


# ---- helpers ------------------------------------------------------------------------------
@contextmanager
def _http_errors() -> Iterator[None]:
    """Translate the owning modules' errors into HTTP errors."""
    try:
        yield
    except (
        BillerNotFound,
        ServiceNotFound,
        FeeRuleNotFound,
        CustomerNotFound,
        VerificationLevelNotFound,
    ) as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    except (DuplicateCatalogName, AlreadyVerified) as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    except (InvalidCatalogData, InvalidFeeRule, InvalidDailyLimit) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error


def _audit_and_commit(db: Session, admin: User, action: str, reason: str) -> None:
    """One audit record for the admin's change, then one commit for both."""
    record_audit(
        db,
        action=action,
        who=f"admin:{admin.id}",
        why=reason,
        performed_by_user_id=admin.id,
    )
    db.commit()


def _biller(biller: AdminBiller) -> AdminBillerResponse:
    return AdminBillerResponse(**asdict(biller))


def _service(service: AdminService) -> AdminServiceResponse:
    return AdminServiceResponse(**asdict(service))


# ---- billers ------------------------------------------------------------------------------
@router.post(
    "/billers",
    response_model=AdminBillerResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a biller",
    responses=WRITE_UNIQUE,
)
def add_biller(
    body: CreateBillerRequest, db: DBSession, admin: AdminCaller
) -> AdminBillerResponse:
    """The integration key names the biller's adapter; it is set once and never edited."""
    with _http_errors():
        biller = create_biller(db, name=body.name, integration_key=body.integration_key)
    _audit_and_commit(db, admin, "AdminCreateBiller", body.reason)
    return _biller(biller)


@router.patch(
    "/billers/{biller_id}",
    response_model=AdminBillerResponse,
    summary="Rename a biller",
    responses=WRITE_UNIQUE,
)
def edit_biller(
    biller_id: BillerId, body: RenameBillerRequest, db: DBSession, admin: AdminCaller
) -> AdminBillerResponse:
    with _http_errors():
        biller = rename_biller(db, biller_id, name=body.name)
    _audit_and_commit(db, admin, "AdminRenameBiller", body.reason)
    return _biller(biller)


def _switch_biller(
    db: Session, admin: User, biller_id: int, body: AdminRequest, *, is_active: bool
) -> AdminBillerResponse:
    with _http_errors():
        biller = set_biller_active(db, biller_id, is_active=is_active)
    action = "AdminEnableBiller" if is_active else "AdminDisableBiller"
    _audit_and_commit(db, admin, action, body.reason)
    return _biller(biller)


@router.post(
    "/billers/{biller_id}/disable",
    response_model=AdminBillerResponse,
    summary="Switch a biller off (customers can no longer see or pay it)",
    responses=WRITE,
)
def disable_biller(
    biller_id: BillerId, body: AdminRequest, db: DBSession, admin: AdminCaller
) -> AdminBillerResponse:
    return _switch_biller(db, admin, biller_id, body, is_active=False)


@router.post(
    "/billers/{biller_id}/enable",
    response_model=AdminBillerResponse,
    summary="Switch a biller back on",
    responses=WRITE,
)
def enable_biller(
    biller_id: BillerId, body: AdminRequest, db: DBSession, admin: AdminCaller
) -> AdminBillerResponse:
    return _switch_biller(db, admin, biller_id, body, is_active=True)


# ---- services -----------------------------------------------------------------------------
@router.post(
    "/billers/{biller_id}/services",
    response_model=AdminServiceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a service to a biller",
    responses=WRITE_UNIQUE,
)
def add_service(
    biller_id: BillerId, body: CreateServiceRequest, db: DBSession, admin: AdminCaller
) -> AdminServiceResponse:
    """required_fields are the customer_inputs keys a bill inquiry will need."""
    with _http_errors():
        service = create_service(
            db,
            biller_id,
            name=body.name,
            fee_rule_id=body.fee_rule_id,
            min_amount=body.min_amount,
            max_amount=body.max_amount,
            required_fields=body.required_fields,
        )
    _audit_and_commit(db, admin, "AdminCreateService", body.reason)
    return _service(service)


@router.patch(
    "/services/{service_id}",
    response_model=AdminServiceResponse,
    summary="Edit a service's name, amount limits or required fields",
    responses=WRITE_UNIQUE,
)
def edit_service(
    service_id: ServiceId, body: EditServiceRequest, db: DBSession, admin: AdminCaller
) -> AdminServiceResponse:
    """Only the fields sent change. The fee is edited with PUT /admin/fee-rules/{id}."""
    with _http_errors():
        service = update_service(
            db,
            service_id,
            name=body.name,
            min_amount=body.min_amount,
            max_amount=body.max_amount,
            required_fields=body.required_fields,
        )
    _audit_and_commit(db, admin, "AdminEditService", body.reason)
    return _service(service)


def _switch_service(
    db: Session, admin: User, service_id: int, body: AdminRequest, *, is_active: bool
) -> AdminServiceResponse:
    with _http_errors():
        service = set_service_active(db, service_id, is_active=is_active)
    action = "AdminEnableService" if is_active else "AdminDisableService"
    _audit_and_commit(db, admin, action, body.reason)
    return _service(service)


@router.post(
    "/services/{service_id}/disable",
    response_model=AdminServiceResponse,
    summary="Switch a service off",
    responses=WRITE,
)
def disable_service(
    service_id: ServiceId, body: AdminRequest, db: DBSession, admin: AdminCaller
) -> AdminServiceResponse:
    return _switch_service(db, admin, service_id, body, is_active=False)


@router.post(
    "/services/{service_id}/enable",
    response_model=AdminServiceResponse,
    summary="Switch a service back on",
    responses=WRITE,
)
def enable_service(
    service_id: ServiceId, body: AdminRequest, db: DBSession, admin: AdminCaller
) -> AdminServiceResponse:
    return _switch_service(db, admin, service_id, body, is_active=True)


# ---- fees, limits, customers --------------------------------------------------------------
@router.put(
    "/fee-rules/{fee_rule_id}",
    response_model=FeeRuleResponse,
    summary="Replace a fee rule's type, values and promotion dates (no redeploy)",
    responses=WRITE,
)
def edit_fee_rule(
    fee_rule_id: FeeRuleId, body: EditFeeRuleRequest, db: DBSession, admin: AdminCaller
) -> FeeRuleResponse:
    """The next fee quote uses the new values at once."""
    rule_values = body.model_dump(exclude={"reason"})
    with _http_errors():
        rule = update_fee_rule(db, fee_rule_id, **rule_values)
    _audit_and_commit(db, admin, "AdminEditFeeRule", body.reason)
    return FeeRuleResponse(**asdict(rule))


@router.put(
    "/verification-levels/{level_name}/daily-limit",
    response_model=DailyLimitResponse,
    summary="Change a verification level's daily limit (no redeploy)",
    responses=WRITE,
)
def edit_daily_limit(
    level_name: LevelName, body: DailyLimitRequest, db: DBSession, admin: AdminCaller
) -> DailyLimitResponse:
    """The next payment of every customer at this level uses the new limit."""
    with _http_errors():
        level = set_daily_limit(db, level_name, body.daily_limit)
    _audit_and_commit(db, admin, "AdminEditDailyLimit", body.reason)
    return DailyLimitResponse(name=level.name, daily_limit=level.daily_limit)


@router.post(
    "/customers/{user_id}/verify",
    response_model=VerifiedCustomerResponse,
    summary="Upgrade a customer to the Verified level",
    responses={**WRITE, 409: {"description": "The customer is already verified."}},
)
def verify_customer(
    user_id: UserId, body: AdminRequest, db: DBSession, admin: AdminCaller
) -> VerifiedCustomerResponse:
    with _http_errors():
        level = upgrade_to_verified(db, user_id)
    _audit_and_commit(db, admin, "AdminUpgradeCustomer", body.reason)
    return VerifiedCustomerResponse(
        user_id=user_id, verification_level=level.name, daily_limit=level.daily_limit
    )


# ---- daily totals -------------------------------------------------------------------------
@router.get(
    "/daily-totals",
    response_model=list[DailyTotalResponse],
    summary="Payments, fees, commissions and failures per biller for one Cairo day",
    responses={**ACCESS, 422: {"description": "No day, or not a YYYY-MM-DD date."}},
)
def get_daily_totals(
    day: Annotated[date, Query(description="The Cairo day, YYYY-MM-DD.")],
    db: DBSession,
    admin: AdminCaller,
) -> list[DailyTotalResponse]:
    """Every biller, sorted by name, zeros included. Read only: nothing is audited."""
    return [DailyTotalResponse(**asdict(row)) for row in daily_totals(db, day)]
