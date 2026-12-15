"""service_ids_for_biller: the ids of a biller's services, for other modules.

Reconciliation uses it to find a biller's payments without importing the
catalog's models (payments only know biller_service_id). Inactive services
are included: a payment made before a service was switched off must still be
reconciled. The ids are sorted; an unknown biller gives an empty list.
"""

from decimal import Decimal

import pytest

import app.modules.biller_catalog as biller_catalog
from app.modules.biller_catalog import Biller, BillerService, service_ids_for_biller


@pytest.fixture
def make_biller(session, fee_rule_id):
    def make(name, service_names, *, inactive=()):
        biller = Biller(name=name, integration_key=name.lower())
        session.add(biller)
        session.flush()
        services = [
            BillerService(
                biller_id=biller.id,
                fee_rule_id=fee_rule_id,
                name=service_name,
                is_active=service_name not in inactive,
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                required_fields=[],
            )
            for service_name in service_names
        ]
        session.add_all(services)
        session.flush()
        return biller, [service.id for service in services]

    return make


def test_service_ids_for_biller_is_exported_from_the_package():
    assert "service_ids_for_biller" in biller_catalog.__all__


def test_returns_only_that_billers_service_ids_sorted(session, make_biller):
    electroco, electroco_ids = make_biller("ElectroCo", ["Prepaid", "Postpaid"])
    make_biller("AquaCo", ["Water"])

    assert service_ids_for_biller(session, electroco.id) == sorted(electroco_ids)


def test_inactive_services_are_included(session, make_biller):
    biller, ids = make_biller("ElectroCo", ["Old", "New"], inactive=("Old",))

    assert service_ids_for_biller(session, biller.id) == sorted(ids)


def test_a_biller_without_services_or_an_unknown_biller_gives_an_empty_list(
    session, make_biller
):
    biller, _ = make_biller("EmptyCo", [])

    assert service_ids_for_biller(session, biller.id) == []
    assert service_ids_for_biller(session, 999_999) == []
