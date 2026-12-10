"""Account status schemas (Pydantic v2): block and unblock a Customer or Agent.

A schema only describes and checks data. The business rules (who may block
whom, already blocked, role checks) stay in account_management_service, which
checks the block data again, so the service is safe even when called without
these schemas.

The target account id is not part of any request body: the route will take it
from the URL path.

The response is limited to account status information: no password hash,
phone number, email, name, shop or terminal data.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

# Limit copied from the database column users.block_reason VARCHAR(255).
MAX_BLOCK_REASON = 255


def _check_future(value: datetime) -> datetime:
    if value <= datetime.now(UTC):
        raise ValueError("must be in the future")
    return value


BlockReasonText = Annotated[
    str,
    Field(min_length=1, max_length=MAX_BLOCK_REASON),
]

# A timezone-aware datetime that is later than the current time.
FutureAwareDatetime = Annotated[AwareDatetime, AfterValidator(_check_future)]


class _Request(BaseModel):
    # extra="forbid": a misspelled or unexpected field is an error, not ignored.
    # str_strip_whitespace: "  text " becomes "text" before the length checks,
    # so a reason made only of spaces is rejected as empty.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class BlockAccountRequest(_Request):
    """Support employee request to block an account."""

    reason: BlockReasonText
    blocked_until: FutureAwareDatetime


class UnblockAccountRequest(_Request):
    """Support employee request to unblock an account.

    It has no fields: unblocking needs only the account id (from the path).
    The empty model makes a route reject any unexpected body content.
    """


class AccountStatusResponse(BaseModel):
    """Account status after a block or unblock (build it from a User)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    role: Literal["Customer", "Agent"]
    status: Literal["Active", "Blocked"]
    blocked_until: datetime | None = None
    block_reason: str | None = None
