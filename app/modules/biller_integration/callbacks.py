"""Receives TopUpNet's later answer and hands it to Payment Processing.

Duplicate callbacks are NOT decided here. The handler registered by
Payment Processing checks the payment state and ignores a second callback
for a payment that is already final (hard case 6).
"""

from fastapi import APIRouter, HTTPException

from app.modules.biller_integration.adapters.base import (
    BillerOutcome, BillerResult)

router = APIRouter()
_handler = None

_STATUS_OUTCOMES = {
    "SUCCESS": BillerOutcome.SUCCESS,
    "FAILED": BillerOutcome.FAILED,
}


def register_callback_handler(handler) -> None:
    """Payment Processing calls this once at startup.

    handler(reference: str, result: BillerResult) -> None
    Pass None to clear it (used by tests).
    """
    global _handler
    _handler = handler


def parse_topupnet_callback(payload: dict) -> tuple[str, BillerResult]:
    reference = payload["reference"]     # KeyError if missing
    status = payload["status"]           # KeyError if missing
    outcome = _STATUS_OUTCOMES.get(status, BillerOutcome.UNKNOWN)
    reason = None if outcome == BillerOutcome.SUCCESS else (
        f"TopUpNet reported {status}")[:255]
    return reference, BillerResult(
        outcome,
        biller_reference=payload.get("biller_reference"),
        reason=reason,
    )


@router.post("/callbacks/topupnet")
def topupnet_callback(payload: dict):
    try:
        reference, result = parse_topupnet_callback(payload)
    except KeyError as exc:
        raise HTTPException(status_code=400,
                            detail=f"Missing field {exc}") from exc
    if _handler is not None:
        _handler(reference, result)
    return {"received": True}
