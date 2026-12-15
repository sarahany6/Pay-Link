"""Read functions for other modules (first user: Reconciliation).

They return PaymentSummary, a frozen copy of the columns reconciliation needs,
never a Payment object, so a caller cannot change a payment except through
the outcome functions (complete_payment, fail_payment).

get_payments_by_references(session, references) -> {reference: PaymentSummary}
    References PayLink does not have are simply absent from the result.
list_payments_for_services(session, biller_service_ids, *, created_from,
        created_before, states) -> [PaymentSummary], ordered by id
    created_from is included, created_before is not ([from, before)).
"""

import dataclasses
import itertools
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import update

import app.modules.payment_processing as payment_processing
from app.modules.biller_catalog import Biller, BillerService
from app.modules.payment_processing import (
    Payment,
    PaymentSummary,
    create_payment,
    get_payments_by_references,
    list_payments_for_services,
)

D = Decimal
NOON = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
WINDOW = {"created_from": NOON - timedelta(hours=1), "created_before": NOON + timedelta(hours=1)}
ALL_STATES = ["Initiated", "Completed", "Unknown", "Refunded"]


@pytest.fixture
def second_service(session, biller_service):
    biller = Biller(name="SecondBiller", integration_key="secondbiller")
    session.add(biller)
    session.flush()
    service = BillerService(
        biller_id=biller.id,
        fee_rule_id=biller_service.fee_rule_id,
        name="Second service",
        min_amount=D("5.00"),
        max_amount=D("10000.00"),
        required_fields=[],
    )
    session.add(service)
    session.flush()
    return service


@pytest.fixture
def make(session, customer):
    """Return a function storing a payment with the given state, time and service."""
    numbers = itertools.count(1)

    def make_one(service, *, state="Initiated", created_at=NOON, requery_count=0,
                 bill_amount="100.00"):
        payment, _ = create_payment(
            session,
            customer_id=customer.id,
            idempotency_key=f"query-key-{next(numbers)}",
            biller_service_id=service.id,
            bill_amount=D(bill_amount),
            fee=D("2.50"),
            customer_inputs={},
        )
        session.execute(
            update(Payment)
            .where(Payment.id == payment.id)
            .values(state=state, created_at=created_at, requery_count=requery_count)
        )
        session.expire_all()
        return payment

    return make_one


def test_the_read_functions_are_exported_from_the_package():
    for name in ("PaymentSummary", "get_payments_by_references",
                 "list_payments_for_services"):
        assert name in payment_processing.__all__


def test_by_references_returns_a_summary_per_known_reference(
    session, biller_service, make
):
    payment = make(biller_service, state="Unknown", requery_count=2)

    found = get_payments_by_references(session, [payment.reference, "PL-NOT-OURS"])

    assert found == {
        payment.reference: PaymentSummary(
            id=payment.id,
            reference=payment.reference,
            biller_service_id=biller_service.id,
            state="Unknown",
            bill_amount=D("100.00"),
            fee=D("2.50"),
            created_at=NOON,
            requery_count=2,
        )
    }


def test_by_references_with_no_references_returns_an_empty_dict(session):
    assert get_payments_by_references(session, []) == {}


def test_a_summary_cannot_be_changed(session, biller_service, make):
    payment = make(biller_service)
    summary = get_payments_by_references(session, [payment.reference])[payment.reference]

    with pytest.raises(dataclasses.FrozenInstanceError):
        summary.state = "Completed"


def test_summary_money_is_decimal(session, biller_service, make):
    payment = make(biller_service, bill_amount="12.30")
    summary = get_payments_by_references(session, [payment.reference])[payment.reference]

    assert type(summary.bill_amount) is Decimal
    assert summary.bill_amount == D("12.30")


def test_list_keeps_only_the_given_services(session, biller_service, second_service, make):
    mine = make(biller_service)
    make(second_service)

    found = list_payments_for_services(
        session, [biller_service.id], states=ALL_STATES, **WINDOW
    )

    assert [summary.id for summary in found] == [mine.id]


def test_list_window_includes_the_start_and_excludes_the_end(session, biller_service, make):
    at_start = make(biller_service, created_at=WINDOW["created_from"])
    make(biller_service, created_at=WINDOW["created_before"])
    make(biller_service, created_at=WINDOW["created_from"] - timedelta(microseconds=1))
    inside = make(biller_service, created_at=WINDOW["created_before"] - timedelta(seconds=1))

    found = list_payments_for_services(
        session, [biller_service.id], states=ALL_STATES, **WINDOW
    )

    assert [summary.id for summary in found] == [at_start.id, inside.id]


def test_list_keeps_only_the_given_states_in_id_order(session, biller_service, make):
    completed = make(biller_service, state="Completed")
    make(biller_service, state="Refunded")
    unknown = make(biller_service, state="Unknown")

    found = list_payments_for_services(
        session, [biller_service.id], states=["Completed", "Unknown"], **WINDOW
    )

    assert [(summary.id, summary.state) for summary in found] == [
        (completed.id, "Completed"),
        (unknown.id, "Unknown"),
    ]


def test_list_with_no_services_or_no_states_returns_nothing(session, biller_service, make):
    make(biller_service, state="Completed")

    assert list_payments_for_services(session, [], states=ALL_STATES, **WINDOW) == []
    assert list_payments_for_services(session, [biller_service.id], states=[], **WINDOW) == []
