"""Adapter for AquaCo (XML, its own error codes)."""

import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

import httpx

from app.config.billers import BillerConfig
from app.modules.biller_integration.adapters.base import (
    BillerAdapter, BillerOutcome, BillerResult, BillerUnavailableError)
from app.modules.biller_integration.adapters.common import (outcome_for_status, path_segment)


# AquaCo's codes translated into text a customer can understand.
ERROR_REASONS = {
    "AQ-01": "Water account not found",
    "AQ-07": "The payment amount is higher than the bill",
}


def _payment_xml(reference: str, account: str, amount: Decimal) -> str:
    # Built with ElementTree, so a value containing "<" cannot break the XML.
    root = ET.Element("PaymentRequest")
    ET.SubElement(root, "Reference").text = reference
    ET.SubElement(root, "Account").text = account
    ET.SubElement(root, "Amount").text = str(amount)
    return ET.tostring(root, encoding="unicode")


class AquaCoAdapter(BillerAdapter):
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
        try:
            amount = ET.fromstring(response.text).findtext("AmountDue")
            return Decimal(amount)
        except (ET.ParseError, TypeError, InvalidOperation) as exc:
            raise BillerUnavailableError("Unreadable bill answer") from exc

    def pay(self, payment_reference: str, account_number: str,
            amount: Decimal) -> BillerResult:
        try:
            response = self._client.post(
                "/payments",
                content=_payment_xml(payment_reference, account_number, amount),
                headers={"content-type": "application/xml"},
            )
        except httpx.HTTPError:
            return BillerResult(
                BillerOutcome.UNKNOWN,
                reason="The biller did not respond in time")
        if response.status_code != 200:
            return BillerResult(
                BillerOutcome.UNKNOWN,
                reason=f"Unexpected biller answer ({response.status_code})")
        return self._payment_result(response.text)

    def query_status(self, payment_reference: str) -> BillerResult:
        try:
            response = self._client.get(f"/payments/{path_segment(payment_reference)}")
        except httpx.HTTPError:
            return BillerResult(
                BillerOutcome.UNKNOWN, reason="The biller is unreachable")
        try:
            status = ET.fromstring(response.text).findtext("Status")
        except ET.ParseError:
            status = None
        return BillerResult(outcome_for_status(status))

    @staticmethod
    def _payment_result(text: str) -> BillerResult:
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return BillerResult(
                BillerOutcome.UNKNOWN, reason="Unreadable biller answer")
        status = root.findtext("Status")
        if status == "OK":
            return BillerResult(
                BillerOutcome.SUCCESS, biller_reference=root.findtext("Ref"))
        code = root.findtext("Code")
        if status == "ERROR" and code:
            return BillerResult(
                BillerOutcome.FAILED,
                error_code=code,
                reason=ERROR_REASONS.get(code, f"The biller refused ({code})"))
        # Anything else (PENDING, empty, unknown page) may still have been
        # processed, so the money stays held.
        return BillerResult(
            BillerOutcome.UNKNOWN, reason="Unclear biller answer")
