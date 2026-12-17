"""Admin writes to the Biller Catalog: add, edit and switch billers and services on/off.

The admin routes (routes/admin_routes.py) call these, then write the audit
record and commit. Transaction ownership: these functions only flush. Every
insert or change runs inside a SAVEPOINT, so a row the database refuses (a
name already used, an unknown fee rule) undoes only that change and the
caller's session stays usable.

Every result is a frozen copy of column values (AdminBiller, AdminService),
never a model object, like the catalog's read functions (queries.py).
The integration key is set once, when the biller is created; the adapter
behind it belongs to Biller Integration, so it is not checked here.
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.biller_catalog.exceptions import (
    BillerNotFound,
    CatalogError,
    DuplicateCatalogName,
    InvalidCatalogData,
    ServiceNotFound,
)
from app.modules.biller_catalog.models import Biller, BillerService
from app.shared.money import money_problem, to_money

MAX_BILLER_NAME = 50  # billers.name VARCHAR(50)
MAX_INTEGRATION_KEY = 50  # billers.integration_key VARCHAR(50)
MAX_SERVICE_NAME = 60  # biller_services.name VARCHAR(60)
MAX_FIELD_NAME = 50  # a required field name: a customer_inputs key
MAX_ID = 2**63 - 1  # BIGINT

# The database constraints a refused write is recognised by (Base's naming
# convention gives them these names).
_DUPLICATE_MESSAGES = {
    "uq_billers_name": "a biller with this name already exists",
    "uq_billers_integration_key": "a biller with this integration key already exists",
    "uq_biller_services_biller_id_name": "the biller already has a service with this name",
}
_FEE_RULE_FOREIGN_KEY = "fk_biller_services_fee_rule_id_fee_rules"


@dataclass(frozen=True)
class AdminBiller:
    """One biller as the admin sees it (the integration key included)."""

    id: int
    name: str
    integration_key: str
    is_active: bool


@dataclass(frozen=True)
class AdminService:
    """One biller service as the admin sees it (the fee rule included)."""

    id: int
    biller_id: int
    name: str
    fee_rule_id: int
    is_active: bool
    min_amount: Decimal
    max_amount: Decimal
    required_fields: tuple[str, ...]


# ---- checks -------------------------------------------------------------------------------
def _clean_text(name: str, value: object, max_length: int) -> str:
    if not isinstance(value, str):
        raise InvalidCatalogData(f"{name} must be text")
    value = value.strip()
    if not value:
        raise InvalidCatalogData(f"{name} must not be blank")
    if len(value) > max_length:
        raise InvalidCatalogData(f"{name} must be at most {max_length} characters")
    return value


def _require_bool(is_active: object) -> bool:
    if not isinstance(is_active, bool):
        raise InvalidCatalogData("is_active must be true or false")
    return is_active


def _check_amounts(min_amount: object, max_amount: object) -> None:
    for name, value in (("min_amount", min_amount), ("max_amount", max_amount)):
        problem = money_problem(value, name)
        if problem:
            raise InvalidCatalogData(problem)
    if max_amount < min_amount:
        raise InvalidCatalogData("max_amount must not be below min_amount")


def _clean_fields(fields: object) -> list[str]:
    """The required field names, trimmed; a list of distinct, non-blank names."""
    if not isinstance(fields, list | tuple):
        raise InvalidCatalogData("required_fields must be a list of field names")
    cleaned: list[str] = []
    for field in fields:
        if not isinstance(field, str) or not field.strip():
            raise InvalidCatalogData("required_fields must hold non-blank text only")
        field = field.strip()
        if len(field) > MAX_FIELD_NAME:
            raise InvalidCatalogData(
                f"required_fields names must be at most {MAX_FIELD_NAME} characters"
            )
        if field in cleaned:
            raise InvalidCatalogData(f"required_fields must not repeat {field!r}")
        cleaned.append(field)
    return cleaned


def _valid_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= MAX_ID


# ---- database helpers ---------------------------------------------------------------------
def _write(session: Session, change: Callable[[], None]) -> None:
    """Make the change and flush it inside a SAVEPOINT; translate a refused row.

    The change is made inside the SAVEPOINT, so if the database refuses it
    the changed object is expired and reads its stored values again.
    """
    try:
        with session.begin_nested():
            change()
            session.flush()
    except IntegrityError as error:
        constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
        if constraint in _DUPLICATE_MESSAGES:
            raise DuplicateCatalogName(_DUPLICATE_MESSAGES[constraint]) from error
        if constraint == _FEE_RULE_FOREIGN_KEY:
            raise InvalidCatalogData("fee rule not found") from error
        raise


def _lock(session: Session, model: type, row_id: object, not_found: type[CatalogError]):
    """Read a Biller or BillerService row again and lock it (SELECT ... FOR UPDATE).

    A bad id (not a positive BIGINT) is reported like an unknown one.
    """
    row = None
    if _valid_id(row_id):
        row = session.get(model, row_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise not_found(f"{model.__name__} {row_id!r} not found")
    return row


def _lock_biller(session: Session, biller_id: int) -> Biller:
    return _lock(session, Biller, biller_id, BillerNotFound)


def _lock_service(session: Session, service_id: int) -> BillerService:
    return _lock(session, BillerService, service_id, ServiceNotFound)


def _biller_copy(biller: Biller) -> AdminBiller:
    return AdminBiller(
        id=biller.id,
        name=biller.name,
        integration_key=biller.integration_key,
        is_active=biller.is_active,
    )


def _service_copy(service: BillerService) -> AdminService:
    return AdminService(
        id=service.id,
        biller_id=service.biller_id,
        name=service.name,
        fee_rule_id=service.fee_rule_id,
        is_active=service.is_active,
        min_amount=service.min_amount,
        max_amount=service.max_amount,
        required_fields=tuple(service.required_fields),
    )


# ---- billers ------------------------------------------------------------------------------
def create_biller(session: Session, *, name: str, integration_key: str) -> AdminBiller:
    """Add an active biller. Raises InvalidCatalogData or DuplicateCatalogName."""
    biller = Biller(
        name=_clean_text("name", name, MAX_BILLER_NAME),
        integration_key=_clean_text("integration_key", integration_key, MAX_INTEGRATION_KEY),
        is_active=True,
    )
    _write(session, lambda: session.add(biller))
    return _biller_copy(biller)


def rename_biller(session: Session, biller_id: int, *, name: str) -> AdminBiller:
    """Change the biller's name (only the name). Raises BillerNotFound,
    InvalidCatalogData or DuplicateCatalogName."""
    name = _clean_text("name", name, MAX_BILLER_NAME)
    biller = _lock_biller(session, biller_id)
    _write(session, lambda: setattr(biller, "name", name))
    return _biller_copy(biller)


def set_biller_active(session: Session, biller_id: int, *, is_active: bool) -> AdminBiller:
    """Switch the biller on or off; doing it twice is not an error.

    A switched-off biller and all its services disappear from the customer
    catalog and cannot be paid (queries.py applies the biller's flag).
    """
    is_active = _require_bool(is_active)
    biller = _lock_biller(session, biller_id)
    _write(session, lambda: setattr(biller, "is_active", is_active))
    return _biller_copy(biller)


# ---- services -----------------------------------------------------------------------------
def create_service(
    session: Session,
    biller_id: int,
    *,
    name: str,
    fee_rule_id: int,
    min_amount: Decimal,
    max_amount: Decimal,
    required_fields: list[str],
) -> AdminService:
    """Add an active service under a biller.

    Raises BillerNotFound, InvalidCatalogData (bad data or an unknown fee
    rule) or DuplicateCatalogName (the biller already has this service name).
    """
    name = _clean_text("name", name, MAX_SERVICE_NAME)
    _check_amounts(min_amount, max_amount)
    fields = _clean_fields(required_fields)
    if not _valid_id(fee_rule_id):
        raise InvalidCatalogData("fee rule not found")
    biller = _lock_biller(session, biller_id)
    service = BillerService(
        biller_id=biller.id,
        fee_rule_id=fee_rule_id,
        name=name,
        is_active=True,
        min_amount=to_money(min_amount),
        max_amount=to_money(max_amount),
        required_fields=fields,
    )
    _write(session, lambda: session.add(service))
    return _service_copy(service)


def update_service(
    session: Session,
    service_id: int,
    *,
    name: str | None = None,
    min_amount: Decimal | None = None,
    max_amount: Decimal | None = None,
    required_fields: list[str] | None = None,
) -> AdminService:
    """Change the given values of a service; None means "keep it".

    A new min or max is checked against the other one as it will be stored.
    The fee rule is edited through Fees and Commissions, not here.
    Raises ServiceNotFound, InvalidCatalogData (also when nothing is given) or
    DuplicateCatalogName.
    """
    if name is None and min_amount is None and max_amount is None and required_fields is None:
        raise InvalidCatalogData("nothing to change")
    if name is not None:
        name = _clean_text("name", name, MAX_SERVICE_NAME)
    fields = _clean_fields(required_fields) if required_fields is not None else None
    service = _lock_service(session, service_id)
    new_min = service.min_amount if min_amount is None else min_amount
    new_max = service.max_amount if max_amount is None else max_amount
    _check_amounts(new_min, new_max)

    def change() -> None:
        if name is not None:
            service.name = name
        service.min_amount = to_money(new_min)
        service.max_amount = to_money(new_max)
        if fields is not None:
            service.required_fields = fields

    _write(session, change)
    return _service_copy(service)


def set_service_active(session: Session, service_id: int, *, is_active: bool) -> AdminService:
    """Switch one service on or off; doing it twice is not an error."""
    is_active = _require_bool(is_active)
    service = _lock_service(session, service_id)
    _write(session, lambda: setattr(service, "is_active", is_active))
    return _service_copy(service)
