"""Adapter for TopUpNet: accepts first, the real result comes by callback."""

from decimal import Decimal, InvalidOperation

import httpx

from app.config.billers import BillerConfig
from app.modules.biller_integration.adapters.base import (
    BillerAdapter, BillerOutcome, BillerResult, BillerUnavailableError)
from app.modules.biller_integration.adapters.common import (
    json_or_none, outcome_for_status, path_segment)


class TopUpNetAdapter(BillerAdapter):
    def __init__(self, config: BillerConfig, transport=None):
        self._client = httpx.Client(
            base_url=config.base_url,
            timeout=config.timeout,
            transport=transport,
        )

    def inquire(self, account_number: str) -> Decimal:
        try:
            response = self._client.get(f"/bills/{path_segment(account_number)}")
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise BillerUnavailableError(str(exc)) from exc
        data = json_or_none(response)
        try:
            return Decimal(data["amount_due"])
        except (TypeError, KeyError, InvalidOperation) as exc:
            raise BillerUnavailableError("Unreadable bill answer") from exc

    def pay(self, payment_reference: str, account_number: str,
            amount: Decimal) -> BillerResult:
        body = {
            "reference": payment_reference,
            "account": account_number,
            "amount": str(amount),
        }
        try:
            response = self._client.post("/payments", json=body)
        except httpx.HTTPError:
            return BillerResult(
                BillerOutcome.UNKNOWN,
                reason="The biller did not respond in time")
        data = json_or_none(response)
        if (response.status_code == 200 and data
                and data.get("status") == "ACCEPTED"):
            # Final result will arrive by callback. Money stays held.
            return BillerResult(
                BillerOutcome.PENDING,
                reason="Accepted, the final result will follow")
        return BillerResult(
            BillerOutcome.UNKNOWN,
            reason=f"Unexpected biller answer ({response.status_code})")

    def query_status(self, payment_reference: str) -> BillerResult:
        try:
            response = self._client.get(f"/payments/{path_segment(payment_reference)}")
        except httpx.HTTPError:
            return BillerResult(
                BillerOutcome.UNKNOWN, reason="The biller is unreachable")
        data = json_or_none(response) if response.status_code == 200 else None
        status = data.get("status") if data else None
        return BillerResult(outcome_for_status(status))
