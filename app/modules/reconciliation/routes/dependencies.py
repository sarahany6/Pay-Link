"""What the reconciliation routes take from outside, as FastAPI dependencies.

Tests replace get_today and get_on_outcome with app.dependency_overrides.
"""
import logging
from collections.abc import Callable
from datetime import date

from fastapi import HTTPException, Request, status

from app.modules.payment_processing import PaymentOutcome
from app.modules.reconciliation.reconciliation_service import today_in_cairo
from app.shared.events import SettlementFileReceived
from app.shared.events.bus import event_bus_from_env

logger = logging.getLogger(__name__)

NOT_UTF8 = "the file is not UTF-8 text"


def get_today() -> date:
    """A report's run_date: today in Cairo, the same as reconcile's default."""
    return today_in_cairo()


def _notify_nobody(outcome: PaymentOutcome) -> None:
    """Used by an app that has no notifier (e.g. a test app)."""


def get_on_outcome(request: Request) -> Callable[[PaymentOutcome], None]:
    """The customer notification for a payment reconcile completed or failed.

    app/main.py builds one shared notifier and stores it in app.state.on_outcome
    (the same object the pay route, the TopUpNet callbacks and the scheduler
    use). It is read from there, so Reconciliation never imports another
    module's routes. An app without it notifies nobody.
    """
    return getattr(request.app.state, "on_outcome", _notify_nobody)


def announce_settlement_file(settlement_file_id: int) -> None:
    """Publish SettlementFileReceived. A broker problem never fails the upload:
    the nightly job and the reconcile route still pick the file up."""
    bus = event_bus_from_env()
    if bus is None:
        return
    try:
        bus.publish(SettlementFileReceived(settlement_file_id))
    except Exception:
        logger.exception("could not announce settlement file %s", settlement_file_id)


def get_file_announcer() -> Callable[[int], None]:
    return announce_settlement_file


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
