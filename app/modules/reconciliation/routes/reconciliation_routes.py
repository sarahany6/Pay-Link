"""Reconciliation API for admins: upload a settlement file, reconcile it, read the report.

The routes only translate HTTP to the reconciliation services
(import_settlement_file, reconcile) and back; the rules live there. Each
writing route records one audit record (record_audit: who "admin:<id>",
why a fixed text, because these routes have no reason field) and then
commits its request's session, so the change and its audit record are
stored together or not at all; the services never commit. A refused write
stores nothing and audits nothing.

Status codes: 201 file stored, 200 report, 422 bad file (detail lists every
problem) or bad query, 409 file name already sent by the biller, 404 unknown
biller / file / report not made yet, 401 no token, 403 not an Admin.
"""

from collections.abc import Callable
from datetime import UTC, date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import User
from app.modules.accounts_wallet.services import record_audit
from app.modules.biller_catalog import get_biller
from app.modules.payment_processing import PaymentOutcome, notify_safely
from app.modules.reconciliation.exceptions import (
    InvalidSettlementFile,
    SettlementFileAlreadyImported,
    SettlementFileNotFound,
)
from app.modules.reconciliation.models import ReconciliationReport, SettlementFile
from app.modules.reconciliation.queries import (
    differences_of,
    get_report_for_file,
    get_settlement_file,
)
from app.modules.reconciliation.reconciliation_service import reconcile
from app.modules.reconciliation.routes.dependencies import (
    get_file_announcer,
    get_on_outcome,
    get_today,
    read_csv_body,
)
from app.modules.reconciliation.schemas.reconciliation import (
    DifferenceResponse,
    ReportResponse,
    SettlementFileResponse,
)
from app.modules.reconciliation.settlement_import import import_settlement_file
from app.shared.auth.dependencies import require_role
from app.shared.database.dependencies import get_db

ADMIN_ROLE = "Admin"

router = APIRouter(prefix="/admin/reconciliation", tags=["Admin - Reconciliation"])

DBSession = Annotated[Session, Depends(get_db)]
AdminCaller = Annotated[User, Depends(require_role(ADMIN_ROLE))]
CsvBody = Annotated[str, Depends(read_csv_body)]
Today = Annotated[date, Depends(get_today)]
OnOutcome = Annotated[Callable[[PaymentOutcome], None], Depends(get_on_outcome)]
Announcer = Annotated[Callable[[int], None], Depends(get_file_announcer)]
BillerId = Annotated[int, Path(gt=0, description="The biller that sent the file.")]
FileId = Annotated[int, Path(gt=0, description="The settlement file's id.")]

BILLER_NOT_FOUND = "Biller not found"
FILE_NOT_FOUND = "Settlement file not found"
NOT_RECONCILED = "Settlement file has not been reconciled yet"

UPLOAD_ACTION = "AdminUploadSettlementFile"
UPLOAD_WHY = "settlement file uploaded"
RECONCILE_ACTION = "AdminReconcileSettlementFile"
RECONCILE_WHY = "settlement reconciled"

ACCESS = {
    401: {"description": "No valid token."},
    403: {"description": "Only an Admin may call this."},
}
CSV_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "text/csv": {
                "schema": {"type": "string"},
                "example": "payment_reference,amount,status\nPL-123,350.00,SUCCESS\n",
            }
        },
    }
}


# ---- helpers ------------------------------------------------------------------------------
def _audit(db: Session, admin: User, action: str, why: str) -> None:
    """One audit record for the admin's action; the route commits it with the change."""
    record_audit(
        db,
        action=action,
        who=f"admin:{admin.id}",
        why=why,
        performed_by_user_id=admin.id,
    )


def _file_response(settlement_file: SettlementFile) -> SettlementFileResponse:
    return SettlementFileResponse(
        id=settlement_file.id,
        biller_id=settlement_file.biller_id,
        file_name=settlement_file.file_name,
        business_date=settlement_file.business_date,
        received_at=settlement_file.received_at.astimezone(UTC),
        line_count=len(settlement_file.lines),
    )


def _report_response(db: Session, report: ReconciliationReport) -> ReportResponse:
    settlement_file = report.settlement_file
    return ReportResponse(
        id=report.id,
        settlement_file_id=settlement_file.id,
        biller_id=settlement_file.biller_id,
        file_name=settlement_file.file_name,
        business_date=settlement_file.business_date,
        run_date=report.run_date,
        generated_at=report.generated_at.astimezone(UTC),
        differences=[
            DifferenceResponse.model_validate(difference, from_attributes=True)
            for difference in differences_of(db, report.id)
        ],
    )


# ---- routes -------------------------------------------------------------------------------
@router.post(
    "/billers/{biller_id}/settlement-files",
    response_model=SettlementFileResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a biller's settlement CSV for one business date",
    openapi_extra=CSV_BODY,
    responses={
        **ACCESS,
        404: {"description": "No such biller."},
        409: {"description": "The biller already sent a file with this name."},
        422: {"description": "A bad file (every problem is listed) or a bad query."},
    },
)
def upload_settlement_file(
    biller_id: BillerId,
    file_name: Annotated[str, Query(description="The file's name, unique per biller.")],
    business_date: Annotated[date, Query(description="The day the file covers.")],
    db: DBSession,
    admin: AdminCaller,
    content: CsvBody,
    announce: Announcer,
) -> SettlementFileResponse:
    """Store the file and its lines. The body is the CSV itself
    (payment_reference,amount,status). A bad file stores nothing."""
    if get_biller(db, biller_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, BILLER_NOT_FOUND)
    try:
        settlement_file = import_settlement_file(
            db,
            biller_id=biller_id,
            file_name=file_name,
            business_date=business_date,
            content=content,
        )
    except InvalidSettlementFile as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.errors) from error
    except SettlementFileAlreadyImported as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    response = _file_response(settlement_file)
    _audit(db, admin, UPLOAD_ACTION, UPLOAD_WHY)
    db.commit()
    announce(response.id)
    return response


@router.post(
    "/settlement-files/{file_id}/reconcile",
    response_model=ReportResponse,
    summary="Reconcile a settlement file and return its report",
    responses={**ACCESS, 404: {"description": "No such settlement file."}},
)
def reconcile_settlement_file(
    file_id: FileId, db: DBSession, admin: AdminCaller, today: Today, on_outcome: OnOutcome
) -> ReportResponse:
    """Compare the file with PayLink's payments and resolve its Unknown payments.

    A file already reconciled returns its first report; nothing is written
    again except a new audit record (the admin asked again).
    The customers of the payments it completed or failed are notified after
    the commit.
    """
    resolved: list[PaymentOutcome] = []
    try:
        report = reconcile(db, file_id, run_date=today, resolved=resolved)
    except SettlementFileNotFound as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, FILE_NOT_FOUND) from error
    response = _report_response(db, report)
    _audit(db, admin, RECONCILE_ACTION, RECONCILE_WHY)
    db.commit()
    for outcome in resolved:
        notify_safely(on_outcome, outcome)
    return response


@router.get(
    "/settlement-files/{file_id}/report",
    response_model=ReportResponse,
    summary="Read a settlement file's reconciliation report",
    responses={
        **ACCESS,
        404: {"description": "No such settlement file, or it is not reconciled yet."},
    },
)
def get_settlement_report(file_id: FileId, db: DBSession, admin: AdminCaller) -> ReportResponse:
    """The report with its differences, in the order they were found."""
    if get_settlement_file(db, file_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, FILE_NOT_FOUND)
    report = get_report_for_file(db, file_id)
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_RECONCILED)
    return _report_response(db, report)
