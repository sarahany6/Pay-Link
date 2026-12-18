"""Request and response schemas of the admin API routes.

The schemas check types only; the rules (names, amounts, fee types, limits)
are checked once, by the functions the routes call, and their errors come
back as 422. Every write request carries a reason (1 to 255 characters after
trimming, the audit_records.why column), and unknown fields are refused, so
a misspelled field is a 422 instead of being silently ignored.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


# ---- requests -----------------------------------------------------------------------------
class AdminRequest(BaseModel):
    """A write request: just the reason (also the body of disable / enable / verify)."""

    model_config = ConfigDict(extra="forbid")

    reason: Reason


class CreateBillerRequest(AdminRequest):
    name: str
    integration_key: str


class RenameBillerRequest(AdminRequest):
    name: str


class CreateServiceRequest(AdminRequest):
    name: str
    fee_rule_id: int = Field(gt=0)
    min_amount: Decimal
    max_amount: Decimal
    required_fields: list[str]


class EditServiceRequest(AdminRequest):
    """Only the given values change; a field left out is kept."""

    name: str | None = None
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    required_fields: list[str] | None = None


class EditFeeRuleRequest(AdminRequest):
    """The whole rule: the type, the values it uses and the promotion dates."""

    fee_type: str
    fixed_amount: Decimal | None = None
    percentage: Decimal | None = None
    minimum_fee: Decimal | None = None
    tier_threshold: Decimal | None = None
    low_tier_fee: Decimal | None = None
    high_tier_fee: Decimal | None = None
    promotion_start: date | None = None
    promotion_end: date | None = None


class DailyLimitRequest(AdminRequest):
    daily_limit: Decimal


# ---- responses ----------------------------------------------------------------------------
class AdminBillerResponse(BaseModel):
    id: int
    name: str
    integration_key: str
    is_active: bool


class AdminServiceResponse(BaseModel):
    id: int
    biller_id: int
    name: str
    fee_rule_id: int
    is_active: bool
    min_amount: Decimal
    max_amount: Decimal
    required_fields: list[str]


class FeeRuleResponse(BaseModel):
    id: int
    name: str
    fee_type: str
    fixed_amount: Decimal | None
    percentage: Decimal | None
    minimum_fee: Decimal | None
    tier_threshold: Decimal | None
    low_tier_fee: Decimal | None
    high_tier_fee: Decimal | None
    promotion_start: date | None
    promotion_end: date | None


class DailyLimitResponse(BaseModel):
    name: str
    daily_limit: Decimal


class VerifiedCustomerResponse(BaseModel):
    user_id: int
    verification_level: str
    daily_limit: Decimal


class DailyTotalResponse(BaseModel):
    """One biller's totals for the day (Completed payments; failures = Failed + Refunded)."""

    biller_id: int
    biller_name: str
    payments: int
    bill_amount: Decimal
    fees: Decimal
    commissions: Decimal
    failures: int
