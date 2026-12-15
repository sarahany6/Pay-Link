"""import_settlement_file: store a biller's settlement file and its lines.

The file is parsed completely first, so a bad file stores nothing. The insert
runs inside a SAVEPOINT (same approach as PaymentRepository.add): if the
biller already sent a file with this name, PostgreSQL refuses it on the
UNIQUE (biller_id, file_name) constraint, only the savepoint is rolled back,
and SettlementFileAlreadyImported is raised. The first copy is kept, because
the second one may have different content. Nothing is committed here: the
caller commits or rolls back.
"""

from datetime import UTC, date, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.reconciliation.exceptions import (
    InvalidSettlementFile,
    SettlementFileAlreadyImported,
)
from app.modules.reconciliation.models import SettlementFile, SettlementLine
from app.modules.reconciliation.settlement_parser import parse_settlement_csv

FILE_NAME_CONSTRAINT = "uq_settlement_files_biller_id_file_name"
MAX_FILE_NAME_LENGTH = 150  # settlement_files.file_name VARCHAR(150)


def _violated_constraint(error: IntegrityError) -> str | None:
    """The name of the constraint PostgreSQL says was broken (psycopg diag)."""
    diag = getattr(error.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _check_file_name(file_name: str) -> None:
    if not file_name.strip():
        raise InvalidSettlementFile(["file_name is blank"])
    if len(file_name) > MAX_FILE_NAME_LENGTH:
        raise InvalidSettlementFile(
            [f"file_name is longer than {MAX_FILE_NAME_LENGTH} characters"]
        )


def import_settlement_file(
    session: Session,
    *,
    biller_id: int,
    file_name: str,
    business_date: date,
    content: str,
) -> SettlementFile:
    """Parse the CSV, then store the file and one line per row (flushed, not committed).

    received_at is the current time. Raises InvalidSettlementFile (bad name or
    content) and SettlementFileAlreadyImported. Nothing is written when it raises.
    """
    _check_file_name(file_name)
    rows = parse_settlement_csv(content)
    settlement_file = SettlementFile(
        biller_id=biller_id,
        file_name=file_name,
        business_date=business_date,
        received_at=datetime.now(UTC),
        lines=[
            SettlementLine(
                payment_reference=row.payment_reference,
                amount=row.amount,
                status=row.status,
            )
            for row in rows
        ],
    )
    try:
        with session.begin_nested():
            session.add(settlement_file)
            session.flush()
    except IntegrityError as error:
        if _violated_constraint(error) == FILE_NAME_CONSTRAINT:
            raise SettlementFileAlreadyImported(
                f"biller {biller_id} already sent a file named {file_name!r}"
            ) from error
        raise
    return settlement_file
