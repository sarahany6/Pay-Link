"""Helpers for the Biller Catalog tests: billers and services written with the
module's own models, and a stand-in for the logged-in user."""

from decimal import Decimal
from itertools import count
from types import SimpleNamespace

from app.modules.biller_catalog import Biller, BillerService

_user_ids = count(1)


def add_biller(session, name, *, is_active=True):
    biller = Biller(name=name, integration_key=name.lower(), is_active=is_active)
    session.add(biller)
    session.flush()
    return biller


def add_service(
    session,
    biller,
    fee_rule_id,
    name,
    *,
    is_active=True,
    required_fields=("meter_number",),
    min_amount="5.00",
    max_amount="10000.00",
):
    service = BillerService(
        biller_id=biller.id,
        fee_rule_id=fee_rule_id,
        name=name,
        is_active=is_active,
        min_amount=Decimal(min_amount),
        max_amount=Decimal(max_amount),
        required_fields=list(required_fields),
    )
    session.add(service)
    session.flush()
    return service


def caller(role):
    """Stands in for the logged-in user; the catalog routes need no users row."""
    return SimpleNamespace(id=next(_user_ids), role=role, status="Active")
