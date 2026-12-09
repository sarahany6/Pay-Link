"""Biller Catalog models.

Importing this package registers both tables on the shared Base.metadata.
"""

from app.modules.biller_catalog.models.biller import Biller
from app.modules.biller_catalog.models.biller_service import BillerService

__all__ = [
    "Biller",
    "BillerService",
]
