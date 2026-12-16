"""Receives TopUpNet's later answer and hands it to Payment Processing.

Every callback must carry an HMAC-SHA256 signature of the raw body, made
with the shared TopUpNet secret. Without a valid signature nothing happens.
Duplicate callbacks are decided by Payment Processing, not here.
"""

import hashlib
import hmac
import json

from fastapi import APIRouter, HTTPException, Request

from app.config.billers import BILLERS
from app.modules.biller_integration.adapters.base import BillerOutcome, BillerResult

router = APIRouter()
SIGNATURE_HEADER = "X-Callback-Signature"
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


def _signature_ok(secret: str, raw: bytes, provided: str | None) -> bool:
    if not secret or not provided:   # fail closed when unconfigured
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def parse_topupnet_callback(payload: dict) -> tuple[str, BillerResult]:
    reference = payload["reference"]     # KeyError if missing
    status = payload["status"]           # KeyError if missing
    biller_reference = payload.get("biller_reference")
    if not isinstance(reference, str) or not isinstance(status, str):
        raise ValueError("reference and status must be strings")  # noqa: TRY004
    if biller_reference is not None and not isinstance(biller_reference, str):
        raise ValueError("biller_reference must be a string")
    outcome = _STATUS_OUTCOMES.get(status, BillerOutcome.UNKNOWN)
    reason = None
    if outcome != BillerOutcome.SUCCESS:
        reason = f"TopUpNet reported {status}"[:255]
    return reference, BillerResult(
        outcome, biller_reference=biller_reference, reason=reason)


@router.post("/callbacks/topupnet")
async def topupnet_callback(request: Request):
    raw = await request.body()
    secret = BILLERS["topupnet"].secret
    if not _signature_ok(secret, raw, request.headers.get(SIGNATURE_HEADER)):
        raise HTTPException(status_code=401, detail="Bad callback signature")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Body is not JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        reference, result = parse_topupnet_callback(payload)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Bad payload: {exc}") from exc
    if _handler is not None:
        _handler(reference, result)
    return {"received": True}
