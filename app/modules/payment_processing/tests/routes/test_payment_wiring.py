"""The wiring: what the payment routes use when no test replaces it, and
the OpenAPI documentation.

  - the fraud check is Member 2's FraudService().check_payment
  - on_outcome is Notifications' make_on_outcome around a publisher with an
    SMS and a Push observer; the same function is given to the TopUpNet
    callbacks in app/main.py
  - pay_bill gets SessionLocal, the real biller adapters and Cairo's date
"""

import importlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI

from app.modules.biller_integration import get_adapter
from app.modules.fraud_checks.services.fraud_service import FraudService
from app.modules.notifications.providers import FakeProvider
from app.modules.notifications.tests.fakes import FakeSessionFactory
from app.modules.payment_processing import PaymentOutcome
from app.modules.payment_processing.routes import dependencies
from app.modules.payment_processing.routes.dependencies import (
    build_on_outcome,
    get_adapter_factory,
    get_fraud_check,
    get_on_outcome,
    get_session_factory,
    get_today,
    phone_number_lookup,
)
from app.modules.payment_processing.routes.payment_routes import router
from app.modules.payment_processing.tests.routes.support import D
from app.shared.database import SessionLocal


def outcome(state, reason=None):
    return PaymentOutcome(
        payment_id=1,
        reference="PAY-1",
        customer_id=7,
        agent_id=None,
        state=state,
        status_reason=reason,
        bill_amount=D("350.00"),
        fee=D("2.50"),
        biller_reference=None,
    )


# ---- the defaults ---------------------------------------------------------------------------
def test_the_default_fraud_check_is_member_2s_fraud_service():
    check = get_fraud_check()

    assert isinstance(check.__self__, FraudService)
    assert check.__func__ is FraudService.check_payment


def test_the_default_session_factory_adapters_and_date():
    assert get_session_factory() is SessionLocal
    assert get_adapter_factory() is get_adapter
    assert get_today() == datetime.now(ZoneInfo("Africa/Cairo")).date()


def test_on_outcome_is_built_once_and_shared():
    assert callable(get_on_outcome())
    assert get_on_outcome() is get_on_outcome()


def test_main_gives_the_same_on_outcome_to_the_topupnet_callbacks():
    import app.main
    from app.modules.biller_integration import callbacks

    main = importlib.reload(app.main)  # registers the handler again, whatever ran before

    assert callbacks._handler.keywords["on_outcome"] is get_on_outcome()
    assert "/payments" in main.app.openapi()["paths"]


# ---- build_on_outcome: the bridge to Notifications ---------------------------------------------
def test_a_completed_payment_is_sent_by_sms_and_push():
    provider = FakeProvider()
    on_outcome = build_on_outcome(provider=provider, recipient_for=lambda cid: f"phone-{cid}")

    on_outcome(outcome("Completed"))

    message = "Payment PAY-1 of 350.00 EGP was completed."
    assert provider.sent == [("phone-7", message), ("phone-7", message)]


def test_a_refunded_payment_is_told_as_failed_with_its_reason():
    provider = FakeProvider()
    on_outcome = build_on_outcome(provider=provider, recipient_for=lambda cid: "phone")

    on_outcome(outcome("Refunded", reason="The payment amount is higher than the bill"))

    assert {message for _, message in provider.sent} == {
        "Payment PAY-1 of 350.00 EGP failed: The payment amount is higher than the bill."
    }


def test_a_rejected_payment_is_not_sent_yet():
    """Notifications does not announce Rejected (reported to Member 4)."""
    provider = FakeProvider()
    on_outcome = build_on_outcome(provider=provider, recipient_for=lambda cid: "phone")

    on_outcome(outcome("Rejected", reason="insufficient funds"))

    assert provider.sent == []


def test_with_a_session_factory_both_notifications_are_saved():
    factory = FakeSessionFactory()
    on_outcome = build_on_outcome(
        provider=FakeProvider(), recipient_for=lambda cid: "phone", session_factory=factory
    )

    on_outcome(outcome("Completed"))

    assert len(factory.sessions) == 2  # one short session per channel
    assert sorted((n.channel, n.status, n.attempts) for n in factory.saved) == [
        ("Push", "Sent", 1),
        ("SMS", "Sent", 1),
    ]


def test_the_direct_path_saves_its_notifications_with_sessionlocal(monkeypatch):
    received = {}

    def recording_build_on_outcome(**kwargs):
        received.update(kwargs)
        return lambda outcome: None

    monkeypatch.setattr(dependencies, "build_on_outcome", recording_build_on_outcome)
    monkeypatch.setattr(dependencies, "event_bus_from_env", lambda: None)

    # __wrapped__ skips @cache, so the cached on_outcome of other tests is not changed.
    get_on_outcome.__wrapped__()

    assert received["session_factory"] is SessionLocal


def test_the_recipient_is_the_customers_phone_number(session_factory, customer, session):
    session.commit()
    recipient_for = phone_number_lookup(session_factory)

    assert recipient_for(customer.id) == customer.phone_number
    with pytest.raises(LookupError):
        recipient_for(999_999)


# ---- OpenAPI documentation ---------------------------------------------------------------
@pytest.mark.parametrize(
    "path, method, codes",
    [
        ("/payments/inquiry", "post", {"200", "401", "403", "422", "503"}),
        ("/payments", "post", {"201", "202", "401", "403", "404", "409", "422", "503"}),
        ("/payments/{reference}", "get", {"200", "401", "403", "404"}),
    ],
)
def test_every_route_is_documented_with_its_response_codes(path, method, codes):
    app = FastAPI()
    app.include_router(router)

    operation = app.openapi()["paths"][path][method]

    assert operation["summary"]
    assert operation["description"]
    assert operation["tags"] == ["Payments"]
    assert codes <= set(operation["responses"])
