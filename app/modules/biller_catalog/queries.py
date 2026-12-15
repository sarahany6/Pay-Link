"""Read functions the Biller Catalog offers to other modules.

Other modules must not import the catalog's models, so they ask here.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.biller_catalog.models import BillerService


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
