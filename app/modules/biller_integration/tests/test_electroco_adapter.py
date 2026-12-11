from decimal import Decimal

import httpx
import pytest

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
    def success(request):
        return httpx.Response(200, json={"status": "SUCCESS"})

    def failed(request):
        return httpx.Response(200, json={"status": "FAILED"})

    def not_found(request):
        return httpx.Response(200, json={"status": "NOT_FOUND"})

    assert make_adapter(success).query_status("P1").outcome == BillerOutcome.SUCCESS
    assert make_adapter(failed).query_status("P1").outcome == BillerOutcome.FAILED
    assert make_adapter(not_found).query_status("P1").outcome == BillerOutcome.UNKNOWN
