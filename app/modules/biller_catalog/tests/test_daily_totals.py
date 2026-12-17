"""daily_totals: per biller, what happened on one Cairo day (US-28).

Rules these tests encode (agreed before writing them):
  - a payment belongs to the Cairo day of its created_at, [00:00, next 00:00),
    the same day rule Reconciliation uses;
  - payments, bill_amount, fees and commissions count Completed payments only;
  - failures count Failed and Refunded payments (a failed payment ends as
    Refunded once its hold is released); Rejected and in-flight payments
    (Initiated, FundsHeld, SentToBiller, Unknown) are not counted;
  - every biller is listed, active or not, zeros included, sorted by name;
  - money is Decimal with 2 places; the result is a list of frozen rows.

The payments, users, ledger and commission rows belong to other modules, so
they are written with plain SQL (table and column names only).
"""

import dataclasses
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import count
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.modules.biller_catalog.daily_totals import BillerDailyTotal, daily_totals
from app.modules.biller_catalog.tests.support import add_biller, add_service

CAIRO = ZoneInfo("Africa/Cairo")
DAY = date(2026, 12, 15)
ZERO = Decimal("0.00")


def at_cairo(day, hour=0, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=CAIRO)


def insert_row(session, table, **values):
    """Insert one row with plain SQL and return its id (names come from the test)."""
    columns = ", ".join(values)
    placeholders = ", ".join(f":{name}" for name in values)
    statement = text(f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) RETURNING id")
    return session.execute(statement, values).scalar_one()


@pytest.fixture
def people(session):
    level_id = insert_row(
        session, "verification_levels", name="Basic", daily_limit=Decimal("5000.00")
    )
    customer_id = insert_row(
        session,
        "users",
        role="Customer",
        full_name="Totals Customer",
        phone_number="01000000101",
        email="totals-customer@example.com",
        password_hash="test-hash",
        verification_level_id=level_id,
    )
    agent_id = insert_row(
        session,
        "users",
        role="Agent",
        full_name="Totals Agent",
        phone_number="01000000102",
        email="totals-agent@example.com",
        password_hash="test-hash",
        shop_name="Totals Shop",
        terminal_id="TERM-TOTALS",
    )
    agent_wallet_id = insert_row(session, "wallets", user_id=agent_id)
    return SimpleNamespace(
        customer_id=customer_id, agent_id=agent_id, agent_wallet_id=agent_wallet_id
    )


@pytest.fixture
def pay(session, people):
    """pay(service, amount, state, created_at, commission=None) -> payment id.

    A commission (Decimal) also writes the agent's credit ledger row and the
    commissions row, the shape Payment Processing writes on completion.
    """
    numbers = count(1)

    def make(service, amount, state, created_at, *, fee="2.50", commission=None):
        number = next(numbers)
        payment_id = insert_row(
            session,
            "payments",
            reference=f"PL-TOTALS-{number:04d}",
            idempotency_key=f"totals-key-{number}",
            customer_id=people.customer_id,
            agent_id=people.agent_id if commission is not None else None,
            biller_service_id=service.id,
            bill_amount=Decimal(amount),
            fee=Decimal(fee),
            state=state,
            created_at=created_at,
        )
        if commission is not None:
            audit_id = insert_row(
                session,
                "audit_records",
                action="SettleFunds",
                who="test",
                why="commission written by the test",
                occurred_at=created_at,
                payment_id=payment_id,
            )
            ledger_id = insert_row(
                session,
                "ledger_entries",
                wallet_id=people.agent_wallet_id,
                payment_id=payment_id,
                audit_record_id=audit_id,
                entry_type="Commission",
                bucket="Available",
                amount=Decimal(commission),
                created_at=created_at,
            )
            insert_row(
                session,
                "commissions",
                payment_id=payment_id,
                agent_id=people.agent_id,
                ledger_entry_id=ledger_id,
                rate=Decimal("40.00"),
                amount=Decimal(commission),
                credited_at=created_at,
            )
        return payment_id

    return make


@pytest.fixture
def catalog(session, fee_rule_id):
    electroco = add_biller(session, "ElectroCo")
    aquaco = add_biller(session, "AquaCo")
    closed = add_biller(session, "ClosedCo", is_active=False)
    return SimpleNamespace(
        electroco=electroco,
        aquaco=aquaco,
        closed=closed,
        prepaid=add_service(session, electroco, fee_rule_id, "Prepaid"),
        postpaid=add_service(session, electroco, fee_rule_id, "Postpaid", is_active=False),
        water=add_service(session, aquaco, fee_rule_id, "Water"),
    )


def zero_row(biller):
    return BillerDailyTotal(
        biller_id=biller.id,
        biller_name=biller.name,
        payments=0,
        bill_amount=ZERO,
        fees=ZERO,
        commissions=ZERO,
        failures=0,
    )


def test_totals_of_a_day_per_biller(session, catalog, pay):
    # ElectroCo: two Completed (one with an agent), one Failed, one Refunded,
    # and payments that must not count.
    pay(catalog.prepaid, "350.00", "Completed", at_cairo(DAY, 10), commission="1.00")
    pay(catalog.postpaid, "100.00", "Completed", at_cairo(DAY, 0, 0))  # inactive service
    pay(catalog.prepaid, "50.00", "Failed", at_cairo(DAY, 11))
    pay(catalog.prepaid, "60.00", "Refunded", at_cairo(DAY, 12))
    for state in ("Rejected", "Initiated", "FundsHeld", "SentToBiller", "Unknown"):
        pay(catalog.prepaid, "70.00", state, at_cairo(DAY, 13))
    # AquaCo: one agent payment.
    pay(catalog.water, "200.00", "Completed", at_cairo(DAY, 23, 59), commission="1.00")

    totals = daily_totals(session, DAY)

    assert totals == [
        BillerDailyTotal(
            biller_id=catalog.aquaco.id,
            biller_name="AquaCo",
            payments=1,
            bill_amount=Decimal("200.00"),
            fees=Decimal("2.50"),
            commissions=Decimal("1.00"),
            failures=0,
        ),
        zero_row(catalog.closed),
        BillerDailyTotal(
            biller_id=catalog.electroco.id,
            biller_name="ElectroCo",
            payments=2,
            bill_amount=Decimal("450.00"),
            fees=Decimal("5.00"),
            commissions=Decimal("1.00"),
            failures=2,
        ),
    ]


def test_the_day_is_the_cairo_day_start_included_end_excluded(session, catalog, pay):
    pay(catalog.water, "10.00", "Completed", at_cairo(DAY, 0, 0))  # first minute: in
    pay(catalog.water, "20.00", "Completed", at_cairo(date(2026, 12, 16)))  # next day: out
    pay(catalog.water, "40.00", "Completed", at_cairo(date(2026, 12, 14), 23, 59))  # out
    # 23:30 UTC on the 14th is 01:30 on the 15th in Cairo: in.
    pay(catalog.water, "80.00", "Completed", datetime(2026, 12, 14, 23, 30, tzinfo=UTC))

    water = next(row for row in daily_totals(session, DAY) if row.biller_name == "AquaCo")

    assert (water.payments, water.bill_amount) == (2, Decimal("90.00"))


def test_a_day_without_payments_lists_every_biller_with_zeros(session, catalog):
    assert daily_totals(session, DAY) == [
        zero_row(catalog.aquaco),
        zero_row(catalog.closed),
        zero_row(catalog.electroco),
    ]


def test_no_billers_gives_an_empty_list(session):
    assert daily_totals(session, DAY) == []


def test_money_is_decimal_with_two_places_and_rows_are_frozen(session, catalog, pay):
    pay(catalog.water, "200.00", "Completed", at_cairo(DAY, 9), commission="1.00")

    row = next(row for row in daily_totals(session, DAY) if row.biller_name == "AquaCo")

    for value in (row.bill_amount, row.fees, row.commissions):
        assert isinstance(value, Decimal)
        assert value.as_tuple().exponent == -2
    zero = next(row for row in daily_totals(session, DAY) if row.biller_name == "ClosedCo")
    assert str(zero.fees) == "0.00"
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.payments = 99


@pytest.mark.parametrize("bad", [datetime(2026, 12, 15, 10, 0), "2026-12-15", None])
def test_day_must_be_a_date(session, bad):
    with pytest.raises(TypeError):
        daily_totals(session, bad)
