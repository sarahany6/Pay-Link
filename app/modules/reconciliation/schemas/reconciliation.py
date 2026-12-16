"""Response schemas of the reconciliation API routes.

Times are shown in UTC, so a report reads the same whether it was just
written or read back from the database (which may hand it back in another
time zone).
"""

from datetime import date, datetime

from pydantic import BaseModel


class SettlementFileResponse(BaseModel):
    id: int
    biller_id: int
    file_name: str
    business_date: date
    received_at: datetime
    line_count: int


class DifferenceResponse(BaseModel):
    """One difference: MissingInPayLink, MissingInSettlement or StatusMismatch."""

    difference_type: str
    payment_reference: str
    paylink_state: str | None
    settlement_status: str | None
    reviewed: bool


class ReportResponse(BaseModel):
    id: int
    settlement_file_id: int
    biller_id: int
    file_name: str
    business_date: date
    run_date: date
    generated_at: datetime
    differences: list[DifferenceResponse]
