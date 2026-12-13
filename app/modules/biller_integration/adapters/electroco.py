"""Adapter for ElectroCo (REST + JSON)."""

from decimal import Decimal, InvalidOperation

import httpx

from app.config.billers import BillerConfig
from app.modules.biller_integration.adapters.base import (
    BillerAdapter, BillerOutcome, BillerResult, BillerUnavailableError)
from app.modules.biller_integration.adapters.common import (
    json_or_none, outcome_for_status, path_segment)


class ElectroCoAdapter(BillerAdapter):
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
            # Timeout or connection problem: we do not know what happened.
            return BillerResult(
                BillerOutcome.UNKNOWN,
                reason="The biller did not respond in time")
        return self._payment_result(response)

    def query_status(self, payment_reference: str) -> BillerResult:
        try:
            response = self._client.get(f"/payments/{path_segment(payment_reference)}")
        except httpx.HTTPError:
            return BillerResult(
                BillerOutcome.UNKNOWN, reason="The biller is unreachable")
        data = json_or_none(response) if response.status_code == 200 else None
        status = data.get("status") if data else None
        return BillerResult(outcome_for_status(status))

    @staticmethod
    def _payment_result(response: httpx.Response) -> BillerResult:
        data = json_or_none(response)
        if data is None:
            return BillerResult(
                BillerOutcome.UNKNOWN, reason="Unreadable biller answer")
        if response.status_code == 200 and data.get("status") == "SUCCESS":
            return BillerResult(
                BillerOutcome.SUCCESS,
                biller_reference=data.get("biller_reference"))
        if response.status_code == 422:
            code = data.get("code")
            return BillerResult(
                BillerOutcome.FAILED,
                error_code=code,
                reason=f"The biller refused the payment ({code})")
        return BillerResult(
            BillerOutcome.UNKNOWN,
            reason=f"Unexpected biller answer ({response.status_code})")
