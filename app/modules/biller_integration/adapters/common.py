"""Helpers shared by every biller adapter."""

import httpx

from app.modules.biller_integration.adapters.base import BillerOutcome

_STATUS_OUTCOMES = {
    "SUCCESS": BillerOutcome.SUCCESS,
    "FAILED": BillerOutcome.FAILED,
}


def json_or_none(response: httpx.Response) -> dict | None:
    """Return the JSON object in the answer, or None if it is not one."""
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def outcome_for_status(status: str | None) -> BillerOutcome:
    """Map a biller status word to an outcome. Anything unknown stays UNKNOWN."""
    return _STATUS_OUTCOMES.get(status, BillerOutcome.UNKNOWN)
