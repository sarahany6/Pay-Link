"""The payment API routes (stage 1): inquiry, pay, and read one payment.

Every test goes through the HTTP API with a test client and the real test
database. The biller, the fraud check and the notification hook are replaced
by dependency overrides (see conftest.py). Hard cases 1, 2 and 3 are here;
hard case 4 (two payments at the same moment) is in
test_payment_routes_concurrency.py, because it needs real separate
transactions.

Status codes (agreed): 201 Completed, 202 Unknown or pending, 422 Rejected or
Failed (the body is the payment), 409 price changed, 503 biller unreachable,
422 invalid request, 404 not found or not yours, 401 no token, 403 wrong role.
A repeated idempotency key returns the first payment as it is now, with the
status code of its state and "created": false.
"""

import pytest

from app.modules.payment_processing.tests.pay_flow.support import (
    BILLER_REFERENCE,
    METER,
    REFUSAL_REASON,
)
from app.modules.payment_processing.tests.routes.support import (
    KEY,
    PAYMENT_FIELDS,
    PROCESSING,
    TOTAL,
    D,
    Verdict,
    balances,
    charge_count,
    inquiry_body,
    pay_body,
    payment_count,
)

START = D("500.00")
CHARGED = D("352.50")


# ---- POST /payments/inquiry ----------------------------------------------------------------
@pytest.mark.parametrize("role", ["customer", "agent"])
def test_inquiry_returns_the_bill_amount_fee_and_total_from_the_biller(
    request, make_client, meter_service, fake_biller, role
):
    client = make_client(request.getfixturevalue(role))

    response = client.post("/payments/inquiry", json=inquiry_body(meter_service))

    assert response.status_code == 200
    assert response.json() == {
        "biller_service_id": meter_service.id,
        "bill_amount": "350.00",
        "fee": "2.50",
        "total": TOTAL,
    }
    assert fake_biller.inquiries == [METER]
    assert fake_biller.payments == []  # an inquiry never pays


def test_inquiry_when_the_biller_is_unreachable_gives_503(
    make_client, customer, meter_service, fake_biller
):
    fake_biller.unreachable = True
    client = make_client(customer)

    response = client.post("/payments/inquiry", json=inquiry_body(meter_service))

    assert response.status_code == 503


def test_inquiry_with_a_missing_required_field_gives_422_without_asking_the_biller(
    make_client, customer, meter_service, fake_biller
):
    client = make_client(customer)
    body = {**inquiry_body(meter_service), "customer_inputs": {}}

    response = client.post("/payments/inquiry", json=body)

    assert response.status_code == 422
    assert response.json()["detail"] == "missing required field: meter_number"
    assert fake_biller.inquiries == []


def test_inquiry_for_an_unknown_service_gives_422(make_client, customer, fake_biller):
    client = make_client(customer)
    body = {"biller_service_id": 999_999, "customer_inputs": {"meter_number": METER}}

    response = client.post("/payments/inquiry", json=body)

    assert response.status_code == 422
    assert response.json()["detail"] == "service is not available"


def test_inquiry_refuses_fields_it_does_not_know(make_client, customer, meter_service):
    client = make_client(customer)

    response = client.post(
        "/payments/inquiry", json=inquiry_body(meter_service, bill_amount="1.00")
    )

    assert response.status_code == 422


@pytest.mark.parametrize("role", ["admin", "support_employee"])
def test_inquiry_by_other_roles_gives_403(request, make_client, meter_service, role):
    client = make_client(request.getfixturevalue(role))

    response = client.post("/payments/inquiry", json=inquiry_body(meter_service))

    assert response.status_code == 403


def test_inquiry_without_a_token_gives_401(make_client, meter_service, fake_biller):
    client = make_client()  # no user: the real authentication runs

    response = client.post("/payments/inquiry", json=inquiry_body(meter_service))

    assert response.status_code == 401
    assert fake_biller.inquiries == []


# ---- POST /payments: a customer pays ----------------------------------------------------------
def test_customer_payment_is_completed_and_charged_from_the_wallet(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 201
    body = response.json()
    assert set(body) == PAYMENT_FIELDS | {"created"}
    assert body["created"] is True
    assert body["state"] == "Completed"
    assert body["status_reason"] is None
    assert (body["bill_amount"], body["fee"], body["total"]) == ("350.00", "2.50", TOTAL)
    assert body["biller_reference"] == BILLER_REFERENCE
    assert body["agent_id"] is None
    assert fake_biller.payments == [(body["reference"], METER, D("350.00"))]
    assert balances(session, wallet) == (START - CHARGED, D("0.00"))


@pytest.mark.parametrize(
    "field, value",
    [("bill_amount", "1.00"), ("fee", "0.00"), ("total", "1.00"), ("agent_id", 1)],
)
def test_client_cannot_send_the_amount_or_the_agent(
    session, make_client, customer, wallet, meter_service, fake_biller, field, value
):
    client = make_client(customer)
    body = pay_body(meter_service)
    body[field] = value  # added to the body itself (pay_body's total= is expected_total)

    response = client.post("/payments", json=body)

    assert response.status_code == 422
    assert payment_count(session) == 0
    assert fake_biller.inquiries == []
    assert balances(session, wallet) == (START, D("0.00"))


def test_expected_total_is_required(session, make_client, customer, wallet, meter_service):
    client = make_client(customer)
    body = pay_body(meter_service)
    del body["expected_total"]

    response = client.post("/payments", json=body)

    assert response.status_code == 422
    assert payment_count(session) == 0


def test_the_amount_charged_is_the_billers_amount(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    """The client only confirms the total it saw; the server asks the biller again."""
    fake_biller.bill_amount = D("120.00")
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service, total="122.50"))

    assert response.status_code == 201
    assert response.json()["bill_amount"] == "120.00"
    assert fake_biller.inquiries == [METER]
    assert balances(session, wallet) == (START - D("122.50"), D("0.00"))


def test_a_changed_price_gives_409_and_creates_nothing(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    fake_biller.bill_amount = D("400.00")  # the bill changed after the client's inquiry
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service, total=TOTAL))

    assert response.status_code == 409
    assert "402.50" in response.json()["detail"]  # the client is told the new total
    assert payment_count(session) == 0
    assert fake_biller.payments == []
    assert balances(session, wallet) == (START, D("0.00"))


# ---- hard case 1: the same key twice ------------------------------------------------------------
def test_same_key_twice_returns_the_first_payment_without_paying_again(
    session, make_client, customer, wallet, meter_service, fake_biller, fraud, outcomes
):
    client = make_client(customer)
    first = client.post("/payments", json=pay_body(meter_service))
    # If the retry asked the biller again it would see 0.00 and answer 409.
    fake_biller.bill_amount = D("0.00")

    second = client.post("/payments", json=pay_body(meter_service))

    assert first.status_code == second.status_code == 201
    assert first.json()["created"] is True
    assert second.json()["created"] is False
    assert second.json()["reference"] == first.json()["reference"]
    assert second.json()["state"] == "Completed"
    assert payment_count(session) == 1
    assert charge_count(session, first.json()["reference"]) == 1
    assert fake_biller.inquiries == [METER]  # the retry did not inquire
    assert len(fake_biller.payments) == 1
    assert len(fraud.calls) == 1
    assert len(outcomes) == 1  # notified once
    assert balances(session, wallet) == (START - CHARGED, D("0.00"))


# ---- hard case 2: biller timeout -----------------------------------------------------------
def test_biller_timeout_gives_202_unknown_with_the_money_held(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    fake_biller.mode = "timeout"
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 202
    body = response.json()
    assert body["state"] == "Unknown"
    assert body["message"] == PROCESSING
    assert balances(session, wallet) == (START - CHARGED, CHARGED)


def test_pending_topupnet_answer_gives_202_being_processed(
    make_client, customer, wallet, meter_service, fake_biller
):
    fake_biller.mode = "pending"
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 202
    assert response.json()["state"] == "SentToBiller"
    assert response.json()["message"] == PROCESSING


# ---- hard case 3: biller refusal -----------------------------------------------------------
def test_biller_refusal_gives_422_with_the_reason_and_the_money_back(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    fake_biller.mode = "refuse"
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 422
    body = response.json()
    assert body["state"] == "Refunded"  # Failed, then the hold was released
    assert body["status_reason"] == REFUSAL_REASON
    assert body["created"] is True
    assert balances(session, wallet) == (START, D("0.00"))


# ---- rejections --------------------------------------------------------------------------------
def test_insufficient_funds_gives_422_rejected_and_never_reaches_the_biller(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    fake_biller.bill_amount = D("600.00")
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service, total="602.50"))

    assert response.status_code == 422
    assert response.json()["state"] == "Rejected"
    assert response.json()["status_reason"] == "insufficient funds"
    assert fake_biller.payments == []
    assert balances(session, wallet) == (START, D("0.00"))


def test_fraud_rejection_gives_422_with_the_rules_reason(
    session, make_client, customer, wallet, meter_service, fake_biller, fraud
):
    fraud.verdict = Verdict(rejected=True, reason="Daily limit of 5,000 EGP exceeded")
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 422
    assert response.json()["state"] == "Rejected"
    assert response.json()["status_reason"] == "Daily limit of 5,000 EGP exceeded"
    assert fake_biller.payments == []
    assert balances(session, wallet) == (START, D("0.00"))


# ---- the fraud check and the notification hook are really called ----------------------------
def test_the_fraud_check_is_called_with_the_payment(
    make_client, customer, wallet, meter_service, fraud
):
    client = make_client(customer)

    client.post("/payments", json=pay_body(meter_service))

    [checked] = fraud.calls
    assert checked.customer_id == customer.id
    assert checked.agent_id is None
    assert checked.biller_service_id == meter_service.id
    assert (checked.bill_amount, checked.fee, checked.total) == (
        D("350.00"),
        D("2.50"),
        CHARGED,
    )


def test_the_notification_hook_gets_the_outcome(
    make_client, customer, wallet, meter_service, outcomes
):
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    [outcome] = outcomes
    assert outcome.reference == response.json()["reference"]
    assert outcome.state == "Completed"
    assert outcome.customer_id == customer.id


# ---- POST /payments: an agent pays for a customer ---------------------------------------------
def test_agent_pays_for_a_customer_from_the_customers_wallet(
    session, make_client, agent, agent_wallet, customer, wallet, meter_service, fraud
):
    client = make_client(agent)

    response = client.post("/payments", json=pay_body(meter_service, customer_id=customer.id))

    assert response.status_code == 201
    assert response.json()["agent_id"] == agent.id
    assert response.json()["state"] == "Completed"
    assert balances(session, wallet) == (START - CHARGED, D("0.00"))
    assert balances(session, agent_wallet)[0] == D("1.00")  # 40% of the 2.50 fee
    assert (fraud.calls[0].customer_id, fraud.calls[0].agent_id) == (customer.id, agent.id)


def test_agent_must_name_the_customer(session, make_client, agent, meter_service):
    client = make_client(agent)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 422
    assert payment_count(session) == 0


def test_customer_cannot_pay_for_someone_else(
    session, make_client, customer, wallet, other_customer, meter_service, fake_biller
):
    client = make_client(customer)

    response = client.post(
        "/payments", json=pay_body(meter_service, customer_id=other_customer.id)
    )

    assert response.status_code == 422
    assert payment_count(session) == 0
    assert fake_biller.inquiries == []


@pytest.mark.parametrize("target", ["other_agent", "unknown"])
def test_agent_paying_for_a_non_customer_gives_404(
    request, session, make_client, agent, meter_service, fake_biller, target
):
    customer_id = 999_999 if target == "unknown" else request.getfixturevalue(target).id
    client = make_client(agent)

    response = client.post("/payments", json=pay_body(meter_service, customer_id=customer_id))

    assert response.status_code == 404
    assert payment_count(session) == 0
    assert fake_biller.inquiries == []


# ---- POST /payments: errors and access --------------------------------------------------------
def test_pay_when_the_biller_is_unreachable_gives_503_and_creates_nothing(
    session, make_client, customer, wallet, meter_service, fake_biller
):
    fake_biller.unreachable = True
    client = make_client(customer)

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 503
    assert payment_count(session) == 0


def test_pay_for_an_unknown_service_gives_422(session, make_client, customer, wallet):
    client = make_client(customer)
    body = {
        "biller_service_id": 999_999,
        "customer_inputs": {"meter_number": METER},
        "idempotency_key": KEY,
        "expected_total": TOTAL,
    }

    response = client.post("/payments", json=body)

    assert response.status_code == 422
    assert payment_count(session) == 0


@pytest.mark.parametrize("role", ["admin", "support_employee"])
def test_pay_by_other_roles_gives_403(request, session, make_client, meter_service, role):
    client = make_client(request.getfixturevalue(role))

    response = client.post("/payments", json=pay_body(meter_service, customer_id=1))

    assert response.status_code == 403
    assert payment_count(session) == 0


def test_pay_without_a_token_gives_401(session, make_client, meter_service, fake_biller):
    client = make_client()

    response = client.post("/payments", json=pay_body(meter_service))

    assert response.status_code == 401
    assert payment_count(session) == 0
    assert fake_biller.inquiries == []


# ---- GET /payments/{reference} --------------------------------------------------------------
def test_customer_reads_their_own_payment(make_client, customer, wallet, meter_service):
    client = make_client(customer)
    reference = client.post("/payments", json=pay_body(meter_service)).json()["reference"]

    response = client.get(f"/payments/{reference}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == PAYMENT_FIELDS  # no customer_inputs, no "created"
    assert body["reference"] == reference
    assert body["state"] == "Completed"
    assert body["total"] == TOTAL


def test_another_customer_gets_404_exactly_like_an_unknown_reference(
    make_client, customer, wallet, other_customer, meter_service
):
    reference = (
        make_client(customer).post("/payments", json=pay_body(meter_service)).json()["reference"]
    )
    other = make_client(other_customer)

    not_yours = other.get(f"/payments/{reference}")
    unknown = other.get("/payments/PAY-DOES-NOT-EXIST")

    assert not_yours.status_code == unknown.status_code == 404
    assert not_yours.json() == unknown.json()  # nothing tells the payment exists


def test_agent_reads_the_payment_they_made_and_no_other_agent_can(
    make_client, agent, agent_wallet, other_agent, customer, wallet, meter_service
):
    made_by = make_client(agent)
    reference = made_by.post(
        "/payments", json=pay_body(meter_service, customer_id=customer.id)
    ).json()["reference"]

    assert made_by.get(f"/payments/{reference}").status_code == 200
    assert make_client(other_agent).get(f"/payments/{reference}").status_code == 404


@pytest.mark.parametrize("role", ["admin", "support_employee"])
def test_read_by_other_roles_gives_403(request, make_client, role):
    client = make_client(request.getfixturevalue(role))

    assert client.get("/payments/PAY-ANY").status_code == 403


def test_read_without_a_token_gives_401(make_client):
    assert make_client().get("/payments/PAY-ANY").status_code == 401
