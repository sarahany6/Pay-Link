"""get_service_for_payment: what the pay-a-bill flow needs to know about a service.

Payment Processing must not import the catalog's models, so it reads this
frozen copy instead.
"""

import dataclasses
from decimal import Decimal

import pytest

import app.modules.biller_catalog as biller_catalog
from app.modules.biller_catalog import (
    Biller,
    BillerService,
    ServiceForPayment,
    get_service_for_payment,
)

D = Decimal


@pytest.fixture
def biller(session):
    biller = Biller(name="ElectroCo", integration_key="electroco")
    session.add(biller)
    session.flush()
    return biller


@pytest.fixture
def service(session, biller, fee_rule_id):
    service = BillerService(
        biller_id=biller.id,
        fee_rule_id=fee_rule_id,
        name="Electricity bill",
        min_amount=D("5.00"),
        max_amount=D("10000.00"),
        required_fields=["meter_number"],
    )
    session.add(service)
    session.flush()
    return service


def test_returns_every_field_the_flow_needs(session, biller, service, fee_rule_id):
    found = get_service_for_payment(session, service.id)

    assert found == ServiceForPayment(
        biller_service_id=service.id,
        biller_id=biller.id,
        integration_key="electroco",
        is_active=True,
        min_amount=D("5.00"),
        max_amount=D("10000.00"),
        required_fields=("meter_number",),
        fee_rule_id=fee_rule_id,
    )


def test_unknown_service_gives_none(session):
    assert get_service_for_payment(session, 999_999) is None


def test_disabled_service_is_returned_as_inactive(session, service):
    service.is_active = False
    session.flush()

    assert get_service_for_payment(session, service.id).is_active is False


def test_service_of_a_disabled_biller_is_inactive(session, biller, service):
    biller.is_active = False
    session.flush()

    assert get_service_for_payment(session, service.id).is_active is False


def test_result_is_frozen_and_its_fields_cannot_be_changed(session, service):
    found = get_service_for_payment(session, service.id)

    with pytest.raises(dataclasses.FrozenInstanceError):
        found.max_amount = D("1.00")
    assert isinstance(found.required_fields, tuple)  # a list could still be changed


def test_values_are_read_fresh_from_the_database(session, service):
    get_service_for_payment(session, service.id)
    session.execute(
        BillerService.__table__.update()
        .where(BillerService.id == service.id)
        .values(max_amount=D("300.00"))
    )

    assert get_service_for_payment(session, service.id).max_amount == D("300.00")


def test_exported_from_the_package():
    assert {"ServiceForPayment", "get_service_for_payment"} <= set(biller_catalog.__all__)
