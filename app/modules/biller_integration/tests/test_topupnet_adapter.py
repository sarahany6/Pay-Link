from decimal import Decimal

import httpx
import pytest

from app.config.billers import BillerConfig
from app.modules.biller_integration.adapters.base import (
    BillerOutcome, BillerUnavailableError)
from app.modules.biller_integration.adapters.topupnet import TopUpNetAdapter

CONFIG = BillerConfig(base_url="http://topupnet", timeout=1)
AMOUNT = Decimal("50.00")


def make_adapter(handler):
    return TopUpNetAdapter(CONFIG, transport=httpx.MockTransport(handler))


def test_accepted_is_pending():
    def handler(request):
        return httpx.Response(200, json={"status": "ACCEPTED"})

    result = make_adapter(handler).pay("P1", "01000000000", AMOUNT)

    assert result.outcome == BillerOutcome.PENDING


def test_timeout_returns_unknown():
    def handler(request):
        raise httpx.ReadTimeout("too slow", request=request)

    result = make_adapter(handler).pay("P1", "01000000000", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_server_error_is_unknown():
    def handler(request):
        return httpx.Response(500)

    result = make_adapter(handler).pay("P1", "01000000000", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_non_json_answer_is_unknown():
    def handler(request):
        return httpx.Response(200, text="<html>oops</html>")

    result = make_adapter(handler).pay("P1", "01000000000", AMOUNT)

    assert result.outcome == BillerOutcome.UNKNOWN


def test_inquire_returns_decimal():
    def handler(request):
        return httpx.Response(200, json={"amount_due": "50.00"})

    assert make_adapter(handler).inquire("01000000000") == Decimal("50.00")


@pytest.mark.parametrize("answer", [
    httpx.Response(200, json={"other": "1"}),
    httpx.Response(200, text="<html>oops</html>"),
])
def test_inquire_unreadable_answer_raises_unavailable(answer):
    def handler(request):
        return answer

    with pytest.raises(BillerUnavailableError):
        make_adapter(handler).inquire("01000000000")


def test_query_status_maps_success():
    def handler(request):
        return httpx.Response(200, json={"status": "SUCCESS"})

    assert make_adapter(handler).query_status("P1").outcome == BillerOutcome.SUCCESS


def test_account_number_cannot_change_the_path():
    seen = {}

    def handler(request):
        seen["path"] = request.url.raw_path
        return httpx.Response(200, json={"amount_due": "1.00"})
    make_adapter(handler).inquire("123/../../admin/mode?debug=1")

    assert seen["path"] == b"/bills/123%2F..%2F..%2Fadmin%2Fmode%3Fdebug%3D1"
