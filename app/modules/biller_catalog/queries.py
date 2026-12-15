"""Read functions the Biller Catalog offers to other modules.

Other modules must not import the catalog's models, so they ask here.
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
