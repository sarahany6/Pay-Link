"""What the reconciliation routes take from outside, as FastAPI dependencies.

Tests replace get_today with app.dependency_overrides.
"""

from datetime import date, datetime

from fastapi import HTTPException, Request, status

from app.modules.reconciliation.reconciliation_service import CAIRO

NOT_UTF8 = "the file is not UTF-8 text"


def get_today() -> date:
    """A report's run_date: today in Cairo, the same as reconcile's default."""
    return datetime.now(CAIRO).date()


async def read_csv_body(request: Request) -> str:
    """The raw request body as text: the settlement CSV.

    Async only to await the body; the route itself stays a plain function. A
    byte order mark is kept: the parser removes it. A body that is not UTF-8
    gets the same 422 shape as a bad file (a list of problems).
    """
    body = await request.body()
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, [NOT_UTF8]) from error
