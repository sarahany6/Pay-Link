"""Biller Catalog module: billers, their services, required input fields.

Public interface: the models, and the read functions for modules that must
not import these models: service_ids_for_biller and get_biller
(Reconciliation), get_service_for_payment with its ServiceForPayment result
(the pay-a-bill flow), and list_active_billers / list_active_services for the
catalog routes. The routes are in routes/catalog_routes.py (app/main.py
includes them).
"""

from app.modules.biller_catalog.models import Biller, BillerService
from app.modules.biller_catalog.queries import (
    BillerSummary,
    CatalogService,
    ServiceForPayment,
    get_biller,
    get_service_for_payment,
    list_active_billers,
    list_active_services,
    service_ids_for_biller,
)

__all__ = [
    "Biller",
    "BillerService",
    "BillerSummary",
    "CatalogService",
    "ServiceForPayment",
    "get_biller",
    "get_service_for_payment",
    "list_active_billers",
    "list_active_services",
    "service_ids_for_biller",
]
