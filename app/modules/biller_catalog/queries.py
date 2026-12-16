"""Read functions the Biller Catalog offers to other modules and its routes.

Other modules must not import the catalog's models, so they ask here. Every
result is a frozen copy of column values, never a model object, so a caller
cannot change the catalog through it.
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.biller_catalog.models import Biller, BillerService


@dataclass(frozen=True)
class ServiceForPayment:
    """What the pay-a-bill flow needs to know about one biller service.

    A frozen copy: the flow cannot change the catalog through it.
    """

    biller_service_id: int
    biller_id: int
    integration_key: str  # picks the biller adapter (get_adapter)
    is_active: bool  # the service AND its biller are active
    min_amount: Decimal
    max_amount: Decimal
    required_fields: tuple[str, ...]  # a tuple, so it cannot be changed either
    fee_rule_id: int


def service_ids_for_biller(session: Session, biller_id: int) -> list[int]:
    """The ids of all the biller's services, sorted; [] for an unknown biller.

    Inactive services are included: a payment made before a service was
    switched off must still be reconciled.
    """
    return list(
        session.scalars(
            select(BillerService.id)
            .where(BillerService.biller_id == biller_id)
            .order_by(BillerService.id)
        )
    )


def get_service_for_payment(
    session: Session, biller_service_id: int
) -> ServiceForPayment | None:
    """The service with its biller's integration key; None for an unknown id.

    Inactive services are returned too, with is_active False, so the caller
    can tell "not available" from "does not exist" if it ever needs to. The
    values are columns read from the database on every call (not model
    objects), so an older copy in the session can never hide an admin's change.
    """
    row = session.execute(
        select(
            BillerService.id,
            BillerService.biller_id,
            Biller.integration_key,
            BillerService.is_active,
            Biller.is_active.label("biller_is_active"),
            BillerService.min_amount,
            BillerService.max_amount,
            BillerService.required_fields,
            BillerService.fee_rule_id,
        )
        .join(Biller, Biller.id == BillerService.biller_id)
        .where(BillerService.id == biller_service_id)
    ).first()
    if row is None:
        return None
    return ServiceForPayment(
        biller_service_id=row.id,
        biller_id=row.biller_id,
        integration_key=row.integration_key,
        is_active=row.is_active and row.biller_is_active,
        min_amount=row.min_amount,
        max_amount=row.max_amount,
        required_fields=tuple(row.required_fields),
        fee_rule_id=row.fee_rule_id,
    )


@dataclass(frozen=True)
class BillerSummary:
    """One biller as the catalog routes and Reconciliation need it."""

    id: int
    name: str
    is_active: bool


@dataclass(frozen=True)
class CatalogService:
    """One active service as the catalog routes show it."""

    id: int
    biller_id: int
    name: str
    min_amount: Decimal
    max_amount: Decimal
    required_fields: tuple[str, ...]


def _summaries(session: Session, *conditions) -> list[BillerSummary]:
    rows = session.execute(
        select(Biller.id, Biller.name, Biller.is_active)
        .where(*conditions)
        .order_by(Biller.name)
    )
    return [BillerSummary(id=row.id, name=row.name, is_active=row.is_active) for row in rows]


def get_biller(session: Session, biller_id: int) -> BillerSummary | None:
    """The biller, active or not; None for an unknown id.

    Inactive billers are returned too: a settlement file can arrive after a
    biller was switched off, so the caller decides what is_active means.
    """
    found = _summaries(session, Biller.id == biller_id)
    return found[0] if found else None


def list_active_billers(session: Session) -> list[BillerSummary]:
    """The active billers, sorted by name."""
    return _summaries(session, Biller.is_active.is_(True))


def list_active_services(session: Session, biller_id: int) -> list[CatalogService]:
    """The active services of an active biller, sorted by name.

    [] for an unknown or inactive biller: a switched-off biller offers nothing,
    the same rule ServiceForPayment.is_active applies.
    """
    rows = session.execute(
        select(
            BillerService.id,
            BillerService.biller_id,
            BillerService.name,
            BillerService.min_amount,
            BillerService.max_amount,
            BillerService.required_fields,
        )
        .join(Biller, Biller.id == BillerService.biller_id)
        .where(
            BillerService.biller_id == biller_id,
            BillerService.is_active.is_(True),
            Biller.is_active.is_(True),
        )
        .order_by(BillerService.name)
    )
    return [
        CatalogService(
            id=row.id,
            biller_id=row.biller_id,
            name=row.name,
            min_amount=row.min_amount,
            max_amount=row.max_amount,
            required_fields=tuple(row.required_fields),
        )
        for row in rows
    ]
