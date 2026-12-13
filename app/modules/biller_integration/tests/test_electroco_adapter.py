from decimal import Decimal

import httpx
import pytest
import hashlib
import hmac

from app.config.billers import BillerConfig
from app.modules.biller_integration.adapters.base import (
    BillerOutcome, BillerUnavailableError)
from app.modules.biller_integration.adapters.electroco import ElectroCoAdapter

CONFIG = BillerConfig(base_url="http://electroco", timeout=1)
AMOUNT = Decimal("100.00")


def make_adapter(handler):
    return ElectroCoAdapter(CONFIG, transport=httpx.MockTransport(handler))


def test_success():
    def handler(request):
        return httpx.Response(
            200, json={"status": "SUCCESS", "biller_reference": "EC-P1"})

    result = make_adapter(handler).pay("P1", "123", AMOUNT)

    assert result.outcome == BillerOutcome.SUCCESS
    assert result.biller_reference == "EC-P1"


def test_non_json_answer_is_unknown():
    def handler(request):
        return httpx.Response(200, text="<html>oops</html>")

    result = make_adapter(handler).pay("P1", "123", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_refusal_is_failed_with_code():
    def handler(request):
        return httpx.Response(422, json={"status": "REFUSED", "code": "E102"})

    result = make_adapter(handler).pay("P1", "123", AMOUNT)

    assert result.outcome == BillerOutcome.FAILED
    assert result.error_code == "E102"


def test_timeout_returns_unknown():
    def handler(request):
        raise httpx.ReadTimeout("too slow", request=request)

    result = make_adapter(handler).pay("P1", "123", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_server_error_is_unknown_not_failed():
    def handler(request):
        return httpx.Response(500)

    result = make_adapter(handler).pay("P1", "123", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_inquire_returns_decimal():
    def handler(request):
        return httpx.Response(200, json={"amount_due": "150.00"})

    assert make_adapter(handler).inquire("123") == Decimal("150.00")


def test_inquire_raises_when_biller_down():
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(BillerUnavailableError):
        make_adapter(handler).inquire("123")


def test_query_status_maps_success_and_failed():
    def reply(status):
        def handler(request):
            return httpx.Response(200, json={"status": status})
        return handler

    def outcome(status):
        return make_adapter(reply(status)).query_status("P1").outcome

    assert outcome("SUCCESS") == BillerOutcome.SUCCESS
    assert outcome("FAILED") == BillerOutcome.FAILED
    assert outcome("NOT_FOUND") == BillerOutcome.UNKNOWN


@pytest.mark.parametrize("body", [
    {"something_else": "1"},
    {"amount_due": "not-a-number"},
])
def test_inquire_unreadable_answer_raises_unavailable(body):
    def handler(request):
        return httpx.Response(200, json=body)

    with pytest.raises(BillerUnavailableError):
        make_adapter(handler).inquire("123")


def test_inquire_html_answer_raises_unavailable():
    def handler(request):
        return httpx.Response(200, text="<html>oops</html>")

    with pytest.raises(BillerUnavailableError):
        make_adapter(handler).inquire("123")


def test_account_number_cannot_change_the_path():
    seen = {}

    def handler(request):
        seen["path"] = request.url.raw_path
        return httpx.Response(200, json={"amount_due": "1.00"})

    make_adapter(handler).inquire("123/../../admin/mode?debug=1")

    assert seen["path"] == b"/bills/123%2F..%2F..%2Fadmin%2Fmode%3Fdebug%3D1"


def test_v2_sends_piasters_and_valid_signature():
    seen = {}

    def handler(request):
        seen["path"] = request.url.raw_path
        seen["body"] = request.content
        seen["sig"] = request.headers.get("X-Signature")
        return httpx.Response(
            200, json={"status": "SUCCESS", "biller_reference": "EC-P1"})

    config = BillerConfig(base_url="http://electroco", timeout=1,
                          secret="s3cret")
    adapter = ElectroCoAdapter(config, transport=httpx.MockTransport(handler))
    result = adapter.pay("P1", "123", Decimal("100.50"))

    assert result.outcome == BillerOutcome.SUCCESS
    assert seen["path"] == b"/v2/payments"
    assert b'"amount_piasters":10050' in seen["body"]
    expected = hmac.new(b"s3cret", seen["body"], hashlib.sha256).hexdigest()
    assert seen["sig"] == expected
