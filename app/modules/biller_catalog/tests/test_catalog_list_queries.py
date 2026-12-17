"""Catalog reads for the catalog routes and the reconciliation upload.

  - get_biller(session, biller_id) -> BillerSummary (id, name, is_active) or
    None. Inactive billers are returned too: a settlement file can arrive
    after a biller was switched off, and the caller decides.
  - list_active_billers(session) -> the active billers, sorted by name.
  - list_active_services(session, biller_id) -> CatalogService rows: the
    active services of an active biller, sorted by name, with their amount
    limits and required_fields (a tuple); [] for an unknown or inactive biller.
The results are frozen copies, like ServiceForPayment, so a caller cannot
change the catalog through them.
"""

import dataclasses
from decimal import Decimal

import pytest

import app.modules.biller_catalog as biller_catalog
from app.modules.biller_catalog import (
    BillerSummary,
    CatalogService,
    get_biller,
    list_active_billers,
    list_active_services,
)

from .support import add_biller, add_service


@pytest.mark.parametrize(
    "name",
    ["BillerSummary", "CatalogService", "get_biller", "list_active_billers",
     "list_active_services"],
)
def test_the_read_functions_are_exported_from_the_package(name):
    assert name in biller_catalog.__all__


def test_get_biller_returns_active_and_inactive_billers(session):
    active = add_biller(session, "ElectroCo")
    closed = add_biller(session, "ClosedCo", is_active=False)

    assert get_biller(session, active.id) == BillerSummary(
        id=active.id, name="ElectroCo", is_active=True
    )
    assert get_biller(session, closed.id) == BillerSummary(
        id=closed.id, name="ClosedCo", is_active=False
    )


def test_get_biller_of_an_unknown_id_gives_none(session):
    assert get_biller(session, 999_999) is None


def test_list_active_billers_leaves_out_inactive_ones_and_sorts_by_name(session):
    water = add_biller(session, "WaterCo")
    add_biller(session, "ClosedCo", is_active=False)
    electro = add_biller(session, "ElectroCo")

    assert list_active_billers(session) == [
        BillerSummary(id=electro.id, name="ElectroCo", is_active=True),
        BillerSummary(id=water.id, name="WaterCo", is_active=True),
    ]


def test_list_active_services_gives_the_limits_and_required_fields(session, fee_rule_id):
    biller = add_biller(session, "ElectroCo")
    service = add_service(
        session, biller, fee_rule_id, "Prepaid",
        required_fields=("meter_number", "governorate"),
        min_amount="10.00", max_amount="5000.00",
    )

    assert list_active_services(session, biller.id) == [
        CatalogService(
            id=service.id,
            biller_id=biller.id,
            name="Prepaid",
            min_amount=Decimal("10.00"),
            max_amount=Decimal("5000.00"),
            required_fields=("meter_number", "governorate"),
        )
    ]


def test_list_active_services_gives_only_that_billers_active_services_by_name(
    session, fee_rule_id
):
    electroco = add_biller(session, "ElectroCo")
    aquaco = add_biller(session, "AquaCo")
    add_service(session, electroco, fee_rule_id, "Prepaid")
    add_service(session, electroco, fee_rule_id, "Old", is_active=False)
    add_service(session, electroco, fee_rule_id, "Postpaid")
    add_service(session, aquaco, fee_rule_id, "Water")

    names = [service.name for service in list_active_services(session, electroco.id)]

    assert names == ["Postpaid", "Prepaid"]


def test_list_active_services_of_an_inactive_or_unknown_biller_is_empty(
    session, fee_rule_id
):
    closed = add_biller(session, "ClosedCo", is_active=False)
    add_service(session, closed, fee_rule_id, "Bill")

    assert list_active_services(session, closed.id) == []
    assert list_active_services(session, 999_999) == []


def test_the_results_are_frozen_copies(session, fee_rule_id):
    biller = add_biller(session, "ElectroCo")
    add_service(session, biller, fee_rule_id, "Prepaid")
    summary = get_biller(session, biller.id)
    (service,) = list_active_services(session, biller.id)

    with pytest.raises(dataclasses.FrozenInstanceError):
        summary.name = "Changed"
    with pytest.raises(dataclasses.FrozenInstanceError):
        service.min_amount = Decimal("0.00")
