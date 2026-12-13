from decimal import Decimal

import httpx
import pytest

from app.config.billers import BillerConfig
from app.modules.biller_integration.adapters.aquaco import AquaCoAdapter
from app.modules.biller_integration.adapters.base import (
    BillerOutcome, BillerUnavailableError)

CONFIG = BillerConfig(base_url="http://aquaco", timeout=1)
AMOUNT = Decimal("100.00")


def xml(status, code="", ref=""):
    return (f"<PaymentResponse><Status>{status}</Status>"
            f"<Code>{code}</Code><Ref>{ref}</Ref></PaymentResponse>")


def make_adapter(handler):
    return AquaCoAdapter(CONFIG, transport=httpx.MockTransport(handler))


def test_success():
    def handler(request):
        return httpx.Response(200, text=xml("OK", ref="AQ-P1"))

    result = make_adapter(handler).pay("P1", "555", AMOUNT)

    assert result.outcome == BillerOutcome.SUCCESS
    assert result.biller_reference == "AQ-P1"


def test_amount_above_bill_is_failed_with_clear_reason():
    def handler(request):
        return httpx.Response(200, text=xml("ERROR", code="AQ-07"))

    result = make_adapter(handler).pay("P1", "555", Decimal("150.00"))

    assert result.outcome == BillerOutcome.FAILED
    assert result.error_code == "AQ-07"
    assert "higher than the bill" in result.reason


def test_unknown_error_code_still_gives_a_reason():
    def handler(request):
        return httpx.Response(200, text=xml("ERROR", code="AQ-99"))

    result = make_adapter(handler).pay("P1", "555", AMOUNT)

    assert result.outcome == BillerOutcome.FAILED
    assert "AQ-99" in result.reason


def test_timeout_returns_unknown():
    def handler(request):
        raise httpx.ReadTimeout("too slow", request=request)

    result = make_adapter(handler).pay("P1", "555", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_server_error_is_unknown_not_failed():
    def handler(request):
        return httpx.Response(500, text="<error/>")

    result = make_adapter(handler).pay("P1", "555", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_broken_xml_answer_is_unknown():
    def handler(request):
        return httpx.Response(200, text="not xml at all")

    result = make_adapter(handler).pay("P1", "555", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_request_is_xml_with_decimal_amount():
    seen = {}

    def handler(request):
        seen["body"] = request.content.decode()
        return httpx.Response(200, text=xml("OK", ref="AQ-P1"))

    make_adapter(handler).pay("P1", "555", Decimal("100.50"))

    assert "<Amount>100.50</Amount>" in seen["body"]
    assert "<Reference>P1</Reference>" in seen["body"]


def test_inquire_returns_decimal():
    def handler(request):
        return httpx.Response(
            200,
            text="<BillResponse><Account>555</Account>"
                 "<AmountDue>100.00</AmountDue></BillResponse>")

    assert make_adapter(handler).inquire("555") == Decimal("100.00")


@pytest.mark.parametrize("text", [
    "<BillResponse></BillResponse>",   # AmountDue missing
    "<BillResponse><AmountDue>abc</AmountDue></BillResponse>",  # not a number
    "not xml at all",
    "<PaymentResponse/>",
    "<PaymentResponse><Status>PENDING</Status></PaymentResponse>",
    '<html xmlns="http://www.w3.org/1999/xhtml"><body>Error</body></html>',
    "<PaymentResponse><Status>ERROR</Status></PaymentResponse>",
])
def test_unclear_answer_is_unknown_not_failed(text):
    def handler(request):
        return httpx.Response(200, text=text)

    result = make_adapter(handler).pay("P1", "555", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


@pytest.mark.parametrize("text", [
    "<BillResponse></BillResponse>",
    "<BillResponse><AmountDue>abc</AmountDue></BillResponse>",
    "not xml at all",
])
def test_inquire_unreadable_answer_raises_unavailable(text):
    def handler(request):
        return httpx.Response(200, text=text)

    with pytest.raises(BillerUnavailableError):
        make_adapter(handler).inquire("555")


def test_inquire_raises_when_biller_down():
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(BillerUnavailableError):
        make_adapter(handler).inquire("555")


def test_query_status_maps_values():
    def reply(status):
        def handler(request):
            return httpx.Response(
                200,
                text=f"<StatusResponse><Status>{status}</Status>"
                     f"</StatusResponse>")
        return handler

    def outcome(status):
        return make_adapter(reply(status)).query_status("P1").outcome

    assert outcome("SUCCESS") == BillerOutcome.SUCCESS
    assert outcome("FAILED") == BillerOutcome.FAILED
    assert outcome("NOT_FOUND") == BillerOutcome.UNKNOWN


def test_account_number_cannot_change_the_path():
    seen = {}

    def handler(request):
        seen["path"] = request.url.raw_path
        return httpx.Response(200, text="<BillResponse><AmountDue>1.00</AmountDue></BillResponse>")

    make_adapter(handler).inquire("123/../../admin/mode?debug=1")

    assert seen["path"] == b"/bills/123%2F..%2F..%2Fadmin%2Fmode%3Fdebug%3D1"
