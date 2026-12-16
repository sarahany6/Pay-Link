"""Response schemas of the biller catalog API routes.

Only what a customer or agent needs to choose a service is shown: the
integration key, the fee rule and the active flags stay internal (the routes
list active rows only, and POST /payments/inquiry gives the fee of a real bill).
"""

from decimal import Decimal

from pydantic import BaseModel


class BillerResponse(BaseModel):
    id: int
    name: str


class ServiceResponse(BaseModel):
    """One service and the inputs a bill inquiry for it needs."""

    id: int
    name: str
    min_amount: Decimal
    max_amount: Decimal
    required_fields: list[str]
