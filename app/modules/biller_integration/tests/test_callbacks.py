import hashlib
import hmac
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config.billers import BILLERS, BillerConfig
from app.modules.biller_integration.adapters.base import BillerOutcome
from app.modules.biller_integration.callbacks import (
    parse_topupnet_callback, register_callback_handler, router)

SECRET = "s3cret"


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setitem(
        BILLERS, "topupnet", BillerConfig(base_url="http://t", secret=SECRET))
    register_callback_handler(None)
    yield
    register_callback_handler(None)


def make_client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def post_signed(client, payload, secret=SECRET):
    raw = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(
        "/callbacks/topupnet", content=raw,
        headers={"content-type": "application/json",
                 "X-Callback-Signature": sig})


def test_parse_success():
    ref, result = parse_topupnet_callback(
        {"reference": "P1", "status": "SUCCESS", "biller_reference": "TU-P1"})

    assert ref == "P1"
    assert result.outcome == BillerOutcome.SUCCESS
    assert result.biller_reference == "TU-P1"


def test_parse_unknown_status_is_unknown():
    _, result = parse_topupnet_callback({"reference": "P1", "status": "???"})

    assert result.outcome == BillerOutcome.UNKNOWN


def test_parse_rejects_non_string_values():
    with pytest.raises(ValueError):
        parse_topupnet_callback({"reference": "P1", "status": ["SUCCESS"]})


def test_unsigned_callback_is_rejected():
    received = []
    register_callback_handler(lambda r, res: received.append(r))

    response = make_client().post(
        "/callbacks/topupnet", json={"reference": "P1", "status": "SUCCESS"})

    assert response.status_code == 401
    assert received == []


def test_wrong_signature_is_rejected():
    response = post_signed(make_client(),
                           {"reference": "P1", "status": "SUCCESS"},
                           secret="wrong")

    assert response.status_code == 401


def test_empty_secret_rejects_everything(monkeypatch):
    monkeypatch.setitem(
        BILLERS, "topupnet", BillerConfig(base_url="http://t", secret=""))

    response = post_signed(make_client(),
                           {"reference": "P1", "status": "SUCCESS"}, secret="")

    assert response.status_code == 401


def test_signed_callback_reaches_handler():
    received = []
    register_callback_handler(
        lambda ref, result: received.append((ref, result.outcome)))

    response = post_signed(make_client(),
                           {"reference": "P1", "status": "SUCCESS"})

    assert response.status_code == 200
    assert received == [("P1", BillerOutcome.SUCCESS)]


@pytest.mark.parametrize("payload", [
    {"reference": "P1", "status": ["SUCCESS"]},
    {"status": "SUCCESS"},
    [1, 2],
])
def test_bad_payload_is_400(payload):
    response = post_signed(make_client(), payload)

    assert response.status_code == 400
