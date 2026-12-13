import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.modules.biller_integration.adapters.base import BillerOutcome
from app.modules.biller_integration.callbacks import (
    parse_topupnet_callback, register_callback_handler, router)


def make_client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def reset_handler():
    register_callback_handler(None)
    yield
    register_callback_handler(None)


def test_parse_success():
    ref, result = parse_topupnet_callback(
        {"reference": "P1", "status": "SUCCESS", "biller_reference": "TU-P1"})

    assert ref == "P1"
    assert result.outcome == BillerOutcome.SUCCESS
    assert result.biller_reference == "TU-P1"


def test_parse_failed():
    _, result = parse_topupnet_callback({"reference": "P1", "status": "FAILED"})

    assert result.outcome == BillerOutcome.FAILED


def test_parse_unknown_status_is_unknown():
    _, result = parse_topupnet_callback({"reference": "P1", "status": "???"})

    assert result.outcome == BillerOutcome.UNKNOWN


def test_endpoint_rejects_missing_field():
    response = make_client().post(
        "/callbacks/topupnet", json={"status": "SUCCESS"})

    assert response.status_code == 400


def test_endpoint_forwards_to_registered_handler():
    received = []
    register_callback_handler(
        lambda ref, result: received.append((ref, result.outcome)))

    response = make_client().post(
        "/callbacks/topupnet", json={"reference": "P1", "status": "SUCCESS"})

    assert response.status_code == 200
    assert received == [("P1", BillerOutcome.SUCCESS)]
