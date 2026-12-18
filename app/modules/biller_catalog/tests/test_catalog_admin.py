"""The admin writes to the catalog (catalog_admin.py), against real PostgreSQL.

Billers: create, rename, switch on/off. Services: create under a biller (with
required_fields and min/max amount), edit, switch on/off. Decisions these
tests encode:
  - the functions only flush; the admin routes commit and write the audit
    record;
  - every result is a frozen copy (AdminBiller / AdminService), never a model,
    like the catalog's read functions;
  - the integration key is given once, at create, and is never edited here;
  - money must be a Decimal with at most 2 places, inside NUMERIC(12,2);
  - switching on or off is idempotent: doing it twice is not an error;
  - a refused write changes nothing and leaves the session usable.
"""

import dataclasses
from decimal import Decimal

import pytest

from app.modules.biller_catalog import (
    BillerSummary,
    get_biller,
    get_service_for_payment,
    list_active_billers,
    list_active_services,
)
from app.modules.biller_catalog.catalog_admin import (
    AdminBiller,
    AdminService,
    create_biller,
    create_service,
    rename_biller,
    set_biller_active,
    set_service_active,
    update_service,
)
from app.modules.biller_catalog.exceptions import (
    BillerNotFound,
    CatalogError,
    DuplicateCatalogName,
    InvalidCatalogData,
    ServiceNotFound,
)
from app.modules.biller_catalog.tests.support import add_biller, add_service

UNKNOWN_ID = 999_999
MAX_MONEY = Decimal("9999999999.99")  # NUMERIC(12,2)


@pytest.fixture
def electroco(session):
    return add_biller(session, "ElectroCo")


@pytest.fixture
def prepaid(session, electroco, fee_rule_id):
    return add_service(session, electroco, fee_rule_id, "Prepaid")


def new_service(session, biller_id, fee_rule_id, **overrides):
    """create_service with valid defaults; overrides replace arguments."""
    arguments = {
        "name": "Postpaid",
        "fee_rule_id": fee_rule_id,
        "min_amount": Decimal("1.00"),
        "max_amount": Decimal("20000.00"),
        "required_fields": ["account_number", "national_id"],
    }
    arguments.update(overrides)
    return create_service(session, biller_id, **arguments)


# ---- the errors ---------------------------------------------------------------------------
def test_every_catalog_error_shares_one_base_class():
    for error in (BillerNotFound, ServiceNotFound, InvalidCatalogData, DuplicateCatalogName):
        assert issubclass(error, CatalogError)
    assert issubclass(InvalidCatalogData, ValueError)


# ---- create_biller ------------------------------------------------------------------------
def test_create_biller_stores_an_active_biller_and_returns_a_frozen_copy(session):
    created = create_biller(session, name="GasCo", integration_key="gasco")

    assert created == AdminBiller(
        id=created.id, name="GasCo", integration_key="gasco", is_active=True
    )
    assert get_biller(session, created.id) == BillerSummary(
        id=created.id, name="GasCo", is_active=True
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        created.name = "Other"


def test_create_biller_strips_the_name_and_the_key(session):
    created = create_biller(session, name="  GasCo ", integration_key=" gasco  ")

    assert (created.name, created.integration_key) == ("GasCo", "gasco")


@pytest.mark.parametrize("field", ["name", "integration_key"])
@pytest.mark.parametrize("bad", ["", "   ", "x" * 51, None, 5])
def test_create_biller_refuses_a_blank_too_long_or_non_text_value(session, field, bad):
    arguments = {"name": "GasCo", "integration_key": "gasco", field: bad}

    with pytest.raises(InvalidCatalogData, match=field):
        create_biller(session, **arguments)

    assert list_active_billers(session) == []


def test_create_biller_accepts_50_characters(session):
    created = create_biller(session, name="N" * 50, integration_key="k" * 50)

    assert len(created.name) == len(created.integration_key) == 50


@pytest.mark.parametrize(
    "arguments",
    [
        {"name": "ElectroCo", "integration_key": "new-key"},
        {"name": "NewCo", "integration_key": "electroco"},
    ],
    ids=["name", "integration_key"],
)
def test_create_biller_refuses_a_name_or_key_already_used(session, electroco, arguments):
    with pytest.raises(DuplicateCatalogName):
        create_biller(session, **arguments)

    # The session is still usable and nothing new was stored.
    assert [biller.name for biller in list_active_billers(session)] == ["ElectroCo"]


# ---- rename_biller ------------------------------------------------------------------------
def test_rename_biller_changes_only_the_name(session, electroco):
    renamed = rename_biller(session, electroco.id, name=" ElectroCo Egypt ")

    assert renamed == AdminBiller(
        id=electroco.id, name="ElectroCo Egypt", integration_key="electroco", is_active=True
    )
    assert get_biller(session, electroco.id).name == "ElectroCo Egypt"


def test_rename_biller_of_an_unknown_id_raises_biller_not_found(session):
    with pytest.raises(BillerNotFound):
        rename_biller(session, UNKNOWN_ID, name="Anything")


def test_rename_biller_to_another_billers_name_raises_duplicate(session, electroco):
    add_biller(session, "AquaCo")

    with pytest.raises(DuplicateCatalogName):
        rename_biller(session, electroco.id, name="AquaCo")

    assert get_biller(session, electroco.id).name == "ElectroCo"


def test_rename_biller_to_its_own_name_is_allowed(session, electroco):
    assert rename_biller(session, electroco.id, name="ElectroCo").name == "ElectroCo"


@pytest.mark.parametrize("bad", ["", "  ", "x" * 51, None])
def test_rename_biller_refuses_a_bad_name(session, electroco, bad):
    with pytest.raises(InvalidCatalogData, match="name"):
        rename_biller(session, electroco.id, name=bad)


# ---- set_biller_active --------------------------------------------------------------------
def test_disabling_a_biller_hides_it_and_its_services(session, electroco, prepaid):
    disabled = set_biller_active(session, electroco.id, is_active=False)

    assert disabled.is_active is False
    assert list_active_billers(session) == []
    assert list_active_services(session, electroco.id) == []
    assert get_service_for_payment(session, prepaid.id).is_active is False


def test_enabling_a_biller_shows_it_again(session, electroco, prepaid):
    set_biller_active(session, electroco.id, is_active=False)

    enabled = set_biller_active(session, electroco.id, is_active=True)

    assert enabled.is_active is True
    assert [biller.id for biller in list_active_billers(session)] == [electroco.id]
    assert get_service_for_payment(session, prepaid.id).is_active is True


def test_disabling_a_biller_twice_is_not_an_error(session, electroco):
    set_biller_active(session, electroco.id, is_active=False)

    assert set_biller_active(session, electroco.id, is_active=False).is_active is False


def test_set_biller_active_of_an_unknown_id_raises_biller_not_found(session):
    with pytest.raises(BillerNotFound):
        set_biller_active(session, UNKNOWN_ID, is_active=False)


@pytest.mark.parametrize("bad", [None, 0, 1, "false"])
def test_set_biller_active_needs_a_real_bool(session, electroco, bad):
    with pytest.raises(InvalidCatalogData, match="is_active"):
        set_biller_active(session, electroco.id, is_active=bad)


# ---- create_service -----------------------------------------------------------------------
def test_create_service_stores_an_active_service_with_its_inputs_and_limits(
    session, electroco, fee_rule_id
):
    created = new_service(session, electroco.id, fee_rule_id)

    assert created == AdminService(
        id=created.id,
        biller_id=electroco.id,
        name="Postpaid",
        fee_rule_id=fee_rule_id,
        is_active=True,
        min_amount=Decimal("1.00"),
        max_amount=Decimal("20000.00"),
        required_fields=("account_number", "national_id"),
    )
    for_payment = get_service_for_payment(session, created.id)
    assert for_payment.is_active is True
    assert for_payment.required_fields == ("account_number", "national_id")
    assert (for_payment.min_amount, for_payment.max_amount) == (
        Decimal("1.00"),
        Decimal("20000.00"),
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        created.name = "Other"


def test_create_service_strips_the_name_and_the_field_names(session, electroco, fee_rule_id):
    created = new_service(
        session, electroco.id, fee_rule_id, name=" Postpaid ", required_fields=[" meter "]
    )

    assert created.name == "Postpaid"
    assert created.required_fields == ("meter",)


def test_create_service_accepts_no_required_fields(session, electroco, fee_rule_id):
    created = new_service(session, electroco.id, fee_rule_id, required_fields=[])

    assert created.required_fields == ()


def test_create_service_accepts_min_equal_to_max(session, electroco, fee_rule_id):
    created = new_service(
        session,
        electroco.id,
        fee_rule_id,
        min_amount=Decimal("50.00"),
        max_amount=Decimal("50.00"),
    )

    assert created.min_amount == created.max_amount == Decimal("50.00")


def test_create_service_under_an_unknown_biller_raises_biller_not_found(session, fee_rule_id):
    with pytest.raises(BillerNotFound):
        new_service(session, UNKNOWN_ID, fee_rule_id)


def test_create_service_with_an_unknown_fee_rule_is_refused(session, electroco):
    with pytest.raises(InvalidCatalogData, match="fee rule"):
        new_service(session, electroco.id, UNKNOWN_ID)

    assert list_active_services(session, electroco.id) == []


def test_create_service_with_a_name_the_biller_already_uses_raises_duplicate(
    session, electroco, prepaid, fee_rule_id
):
    with pytest.raises(DuplicateCatalogName):
        new_service(session, electroco.id, fee_rule_id, name="Prepaid")

    assert [service.name for service in list_active_services(session, electroco.id)] == [
        "Prepaid"
    ]


def test_another_biller_may_use_the_same_service_name(session, prepaid, fee_rule_id):
    aquaco = add_biller(session, "AquaCo")

    assert new_service(session, aquaco.id, fee_rule_id, name="Prepaid").name == "Prepaid"


@pytest.mark.parametrize(
    "amounts",
    [
        {"min_amount": 1.0},
        {"min_amount": 1},
        {"min_amount": "1.00"},
        {"max_amount": None},
        {"min_amount": Decimal("-1.00")},
        {"min_amount": Decimal("1.005")},
        {"max_amount": Decimal("20000.001")},
        {"min_amount": Decimal("30.00"), "max_amount": Decimal("20.00")},
        {"max_amount": MAX_MONEY + Decimal("0.01")},
        {"min_amount": Decimal("NaN")},
    ],
    ids=[
        "float",
        "int",
        "text",
        "missing max",
        "negative",
        "3 places min",
        "3 places max",
        "max below min",
        "above NUMERIC(12,2)",
        "NaN",
    ],
)
def test_create_service_refuses_bad_amounts(session, electroco, fee_rule_id, amounts):
    with pytest.raises(InvalidCatalogData, match="amount"):
        new_service(session, electroco.id, fee_rule_id, **amounts)

    assert list_active_services(session, electroco.id) == []


@pytest.mark.parametrize(
    "fields",
    [
        "meter_number",
        None,
        ["meter_number", ""],
        ["  "],
        ["meter_number", 5],
        ["meter_number", " meter_number"],
        ["x" * 51],
    ],
    ids=["text not list", "none", "blank item", "spaces item", "non-text item", "repeat", "long"],
)
def test_create_service_refuses_bad_required_fields(session, electroco, fee_rule_id, fields):
    with pytest.raises(InvalidCatalogData, match="required_fields"):
        new_service(session, electroco.id, fee_rule_id, required_fields=fields)


@pytest.mark.parametrize("bad", ["", "  ", "x" * 61, None])
def test_create_service_refuses_a_bad_name(session, electroco, fee_rule_id, bad):
    with pytest.raises(InvalidCatalogData, match="name"):
        new_service(session, electroco.id, fee_rule_id, name=bad)


# ---- update_service -----------------------------------------------------------------------
def test_update_service_changes_only_what_is_given(session, prepaid, fee_rule_id):
    updated = update_service(session, prepaid.id, max_amount=Decimal("15000.00"))

    assert updated == AdminService(
        id=prepaid.id,
        biller_id=prepaid.biller_id,
        name="Prepaid",
        fee_rule_id=fee_rule_id,
        is_active=True,
        min_amount=Decimal("5.00"),
        max_amount=Decimal("15000.00"),
        required_fields=("meter_number",),
    )
    assert get_service_for_payment(session, prepaid.id).max_amount == Decimal("15000.00")


def test_update_service_can_change_name_amounts_and_required_fields_together(session, prepaid):
    updated = update_service(
        session,
        prepaid.id,
        name="Prepaid meter",
        min_amount=Decimal("10.00"),
        max_amount=Decimal("500.00"),
        required_fields=["meter_number", "governorate"],
    )

    assert updated.name == "Prepaid meter"
    assert (updated.min_amount, updated.max_amount) == (Decimal("10.00"), Decimal("500.00"))
    assert updated.required_fields == ("meter_number", "governorate")


def test_update_service_checks_a_new_min_against_the_stored_max(session, prepaid):
    # prepaid's stored max is 10000.00
    with pytest.raises(InvalidCatalogData, match="amount"):
        update_service(session, prepaid.id, min_amount=Decimal("10000.01"))

    assert get_service_for_payment(session, prepaid.id).min_amount == Decimal("5.00")


def test_update_service_with_nothing_to_change_is_refused(session, prepaid):
    with pytest.raises(InvalidCatalogData, match="nothing to change"):
        update_service(session, prepaid.id)


def test_update_service_of_an_unknown_id_raises_service_not_found(session):
    with pytest.raises(ServiceNotFound):
        update_service(session, UNKNOWN_ID, name="Anything")


def test_update_service_to_a_name_the_biller_already_uses_raises_duplicate(
    session, electroco, prepaid, fee_rule_id
):
    add_service(session, electroco, fee_rule_id, "Postpaid")

    with pytest.raises(DuplicateCatalogName):
        update_service(session, prepaid.id, name="Postpaid")

    assert get_service_for_payment(session, prepaid.id) is not None


@pytest.mark.parametrize(
    "change",
    [
        {"min_amount": 3.5},
        {"max_amount": Decimal("1.234")},
        {"required_fields": ["a", "a"]},
        {"name": "  "},
    ],
    ids=["float", "3 places", "repeated field", "blank name"],
)
def test_update_service_validates_like_create(session, prepaid, change):
    with pytest.raises(InvalidCatalogData):
        update_service(session, prepaid.id, **change)


# ---- set_service_active -------------------------------------------------------------------
def test_disabling_a_service_hides_it_from_customers(session, electroco, prepaid):
    disabled = set_service_active(session, prepaid.id, is_active=False)

    assert disabled.is_active is False
    assert list_active_services(session, electroco.id) == []
    assert get_service_for_payment(session, prepaid.id).is_active is False


def test_enabling_a_service_shows_it_again(session, electroco, prepaid):
    set_service_active(session, prepaid.id, is_active=False)

    assert set_service_active(session, prepaid.id, is_active=True).is_active is True
    assert [service.id for service in list_active_services(session, electroco.id)] == [
        prepaid.id
    ]


def test_disabling_a_service_twice_is_not_an_error(session, prepaid):
    set_service_active(session, prepaid.id, is_active=False)

    assert set_service_active(session, prepaid.id, is_active=False).is_active is False


def test_set_service_active_of_an_unknown_id_raises_service_not_found(session):
    with pytest.raises(ServiceNotFound):
        set_service_active(session, UNKNOWN_ID, is_active=False)


def test_set_service_active_needs_a_real_bool(session, prepaid):
    with pytest.raises(InvalidCatalogData, match="is_active"):
        set_service_active(session, prepaid.id, is_active="no")
