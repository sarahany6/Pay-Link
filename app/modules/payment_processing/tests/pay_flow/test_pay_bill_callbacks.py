"""TopUpNet: PENDING from pay_bill, then the final answer by callback (stage 3).

handle_biller_callback is what Payment Processing registers with
biller_integration's register_callback_handler (via register_payment_callbacks).
It finds the payment by reference and completes or fails it. The first event
wins: a duplicate or late callback (hard case 6) is ignored and logged, raises
nothing (so the route still answers 200) and writes nothing.

Same setup as stage 1: one rolled-back connection, savepoint "commits".
"""

import ast
import hashlib
import hmac
import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import app.main
from app.config.billers import BILLERS, BillerConfig
from app.modules.accounts_wallet.models import LedgerEntry
from app.modules.accounts_wallet.services import get_wallet_balances
from app.modules.biller_integration import (
    BillerOutcome,
    BillerResult,
    register_callback_handler,
)
from app.modules.biller_integration.callbacks import SIGNATURE_HEADER
from app.modules.biller_integration.callbacks import router as callback_router
from app.modules.payment_processing import (
    Payment,
    PaymentStateChange,
    handle_biller_callback,
    inquire_bill,
    pay_bill,
    register_payment_callbacks,
)
from app.modules.payment_processing.tests.pay_flow.support import (
    START_BALANCE,
    add_service,
)

D = Decimal
TOTAL = D("352.50")
PHONE = "01012345678"
TOPUP_REFERENCE = "TU-5566"
SECRET = "test-callback-secret"
CALLBACK_SOURCE = "biller:topupnet:callback"


# ---- fixtures and helpers -------------------------------------------------------------------
@pytest.fixture
def topup_service(session):
    return add_service(
        session,
        biller_name="TopUpNet",
        integration_key="topupnet",
        required_fields=("phone_number",),
    )


@pytest.fixture
def pending(session, customer, wallet, topup_service, session_factory, fake_biller,
            get_fake_adapter, record_outcome):
    """A TopUpNet payment that pay_bill left PENDING: SentToBiller, money held."""
    inquiry = inquire_bill(
        session,
        biller_service_id=topup_service.id,
        customer_inputs={"phone_number": PHONE},
        today=date(2026, 12, 15),
        get_adapter=get_fake_adapter,
    )
    fake_biller.mode = "pending"
    outcome, _ = pay_bill(
        session_factory,
        inquiry=inquiry,
        customer_id=customer.id,
        idempotency_key="key-1",
        get_adapter=get_fake_adapter,
        on_outcome=record_outcome,
    )
    return outcome


@pytest.fixture(autouse=True)
def no_registered_handler():
    """Every test starts and ends with no callback handler registered."""
    register_callback_handler(None)
    yield
    register_callback_handler(None)


def success(biller_reference=TOPUP_REFERENCE):
    return BillerResult(BillerOutcome.SUCCESS, biller_reference=biller_reference)


def failed():
    # what biller_integration's parse_topupnet_callback makes of {"status": "FAILED"}
    return BillerResult(BillerOutcome.FAILED, reason="TopUpNet reported FAILED")


def stored(session, reference):
    session.expire_all()
    return session.scalars(select(Payment).where(Payment.reference == reference)).one()


def rows(session, model, *conditions):
    return session.scalar(select(func.count()).select_from(model).where(*conditions))


def charges(session, payment_id):
    return rows(
        session,
        LedgerEntry,
        LedgerEntry.payment_id == payment_id,
        LedgerEntry.entry_type == "Charge",
    )


def history_rows(session, payment_id):
    return rows(session, PaymentStateChange, PaymentStateChange.payment_id == payment_id)


def balances(session, wallet):
    session.expire_all()
    return get_wallet_balances(session, wallet.id)


# ---- PENDING ------------------------------------------------------------------------------------
def test_pending_payment_stays_sent_to_biller_with_the_money_held(
    session, wallet, pending, outcomes
):
    payment = stored(session, pending.reference)

    assert payment.state == "SentToBiller" == pending.state
    assert payment.status_reason is None
    assert payment.next_requery_at is None  # it is accepted, not Unknown
    money = balances(session, wallet)
    assert (money.available, money.held) == (START_BALANCE - TOTAL, TOTAL)
    assert rows(session, LedgerEntry, LedgerEntry.payment_id == payment.id) == 2  # the hold
    assert [o.state for o in outcomes] == ["SentToBiller"]  # "being processed"


# ---- the final answer by callback -----------------------------------------------------------
def test_success_callback_completes_the_payment_and_stores_the_reference(
    session, wallet, pending, session_factory, record_outcome, outcomes
):
    outcome = handle_biller_callback(
        session_factory, pending.reference, success(), on_outcome=record_outcome
    )

    payment = stored(session, pending.reference)
    assert payment.state == "Completed" == outcome.state
    assert payment.biller_reference == TOPUP_REFERENCE
    assert charges(session, payment.id) == 1
    assert balances(session, wallet).available == START_BALANCE - TOTAL
    assert [o.state for o in outcomes] == ["SentToBiller", "Completed"]
    last_source = session.scalars(
        select(PaymentStateChange.trigger_source)
        .where(PaymentStateChange.payment_id == payment.id)
        .order_by(PaymentStateChange.id.desc())
    ).first()
    assert last_source == CALLBACK_SOURCE


def test_failed_callback_fails_releases_and_refunds_with_the_reason(
    session, wallet, pending, session_factory, record_outcome, outcomes
):
    outcome = handle_biller_callback(
        session_factory, pending.reference, failed(), on_outcome=record_outcome
    )

    payment = stored(session, pending.reference)
    assert payment.state == "Refunded" == outcome.state
    assert payment.status_reason == "TopUpNet reported FAILED"
    money = balances(session, wallet)
    assert (money.available, money.held) == (START_BALANCE, D("0.00"))
    assert charges(session, payment.id) == 0
    assert [o.state for o in outcomes] == ["SentToBiller", "Refunded"]


def test_callback_also_resolves_a_payment_that_timed_out(
    session, customer, wallet, meter_service, session_factory, fake_biller, get_fake_adapter
):
    inquiry = inquire_bill(
        session,
        biller_service_id=meter_service.id,
        customer_inputs={"meter_number": "MTR-1"},
        today=date(2026, 12, 15),
        get_adapter=get_fake_adapter,
    )
    fake_biller.mode = "timeout"
    unknown, _ = pay_bill(
        session_factory,
        inquiry=inquiry,
        customer_id=customer.id,
        idempotency_key="key-2",
        get_adapter=get_fake_adapter,
    )
    assert unknown.state == "Unknown"

    outcome = handle_biller_callback(session_factory, unknown.reference, success())

    assert outcome.state == "Completed"
    assert stored(session, unknown.reference).state == "Completed"


# ---- hard case 6: the same callback twice, and other events to ignore ------------------------
def test_second_success_callback_is_ignored_and_logged(
    session, wallet, pending, session_factory, record_outcome, outcomes, caplog
):
    handle_biller_callback(
        session_factory, pending.reference, success(), on_outcome=record_outcome
    )
    payment_id = stored(session, pending.reference).id
    history_before = history_rows(session, payment_id)

    with caplog.at_level(logging.WARNING):
        second = handle_biller_callback(
            session_factory, pending.reference, success(), on_outcome=record_outcome
        )

    assert second is None  # ignored, and no exception reaches the route
    assert stored(session, pending.reference).state == "Completed"
    assert charges(session, payment_id) == 1  # completed once, charged once
    assert history_rows(session, payment_id) == history_before  # nothing written
    assert [o.state for o in outcomes] == ["SentToBiller", "Completed"]  # no second SMS
    assert balances(session, wallet).available == START_BALANCE - TOTAL
    assert any(
        record.levelno == logging.WARNING and pending.reference in record.getMessage()
        for record in caplog.records
    )


def test_late_failure_after_success_is_ignored(
    session, wallet, pending, session_factory
):
    handle_biller_callback(session_factory, pending.reference, success())

    late = handle_biller_callback(session_factory, pending.reference, failed())

    assert late is None
    payment = stored(session, pending.reference)
    assert (payment.state, payment.status_reason) == ("Completed", None)
    assert balances(session, wallet).available == START_BALANCE - TOTAL


def test_callback_with_an_unclear_status_changes_nothing(
    session, pending, session_factory, caplog
):
    unclear = BillerResult(BillerOutcome.UNKNOWN, reason="TopUpNet reported ???")

    with caplog.at_level(logging.WARNING):
        result = handle_biller_callback(session_factory, pending.reference, unclear)

    assert result is None
    assert stored(session, pending.reference).state == "SentToBiller"
    assert any(pending.reference in record.getMessage() for record in caplog.records)


def test_callback_for_an_unknown_reference_is_ignored_and_logged(
    session, session_factory, caplog
):
    with caplog.at_level(logging.WARNING):
        result = handle_biller_callback(session_factory, "PL-NOSUCHPAYMENT", success())

    assert result is None
    assert rows(session, Payment) == 0
    assert any("PL-NOSUCHPAYMENT" in record.getMessage() for record in caplog.records)


def test_failing_on_outcome_after_a_callback_never_changes_the_payment(
    session, pending, session_factory, caplog
):
    def broken(outcome):
        raise RuntimeError("SMS provider down")

    with caplog.at_level(logging.ERROR):
        outcome = handle_biller_callback(
            session_factory, pending.reference, success(), on_outcome=broken
        )

    assert outcome.state == "Completed"
    assert stored(session, pending.reference).state == "Completed"
    assert any(pending.reference in record.getMessage() for record in caplog.records)


# ---- registration: through biller_integration's real callback route ---------------------------
@pytest.fixture
def signed_client(monkeypatch):
    """The TopUpNet callback route in a small app, with a known secret."""
    monkeypatch.setitem(BILLERS, "topupnet", BillerConfig(base_url="http://t", secret=SECRET))
    api = FastAPI()
    api.include_router(callback_router)
    client = TestClient(api)

    def post(payload):
        raw = json.dumps(payload, separators=(",", ":")).encode()
        signature = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
        return client.post(
            "/callbacks/topupnet",
            content=raw,
            headers={"content-type": "application/json", SIGNATURE_HEADER: signature},
        )

    return post


def test_registered_handler_completes_once_through_the_route(
    session, pending, session_factory, signed_client, record_outcome, outcomes
):
    register_payment_callbacks(session_factory=session_factory, on_outcome=record_outcome)
    body = {
        "reference": pending.reference,
        "status": "SUCCESS",
        "biller_reference": TOPUP_REFERENCE,
    }

    first = signed_client(body)
    second = signed_client(body)  # hard case 6 through the real route

    assert (first.status_code, second.status_code) == (200, 200)
    payment = stored(session, pending.reference)
    assert payment.state == "Completed"
    assert charges(session, payment.id) == 1
    assert [o.state for o in outcomes] == ["SentToBiller", "Completed"]


def test_the_app_registers_the_payment_callbacks_at_startup():
    """app/main.py calls register_payment_callbacks with the app's SessionLocal."""
    tree = ast.parse(Path(app.main.__file__).read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", None) == "register_payment_callbacks"
    ]

    assert len(calls) == 1
    keywords = {kw.arg: getattr(kw.value, "id", None) for kw in calls[0].keywords}
    assert keywords.get("session_factory") == "SessionLocal"
