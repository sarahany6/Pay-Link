"""record_commission against real PostgreSQL (one connection, rolled back after each test).

record_commission stores the commissions row of one completed agent payment.
Decisions these tests encode (agreed before writing them):
  - an amount of 0.00 is refused: the ledger forbids zero amounts, so a zero
    commission has no credit row for ledger_entry_id to point to;
  - a payment that already has a commission, or a ledger row that is already
    used by another commission, raises CommissionAlreadyRecorded;
  - amount, rate and credited_at are checked before the database is touched,
    and a bad value raises InvalidCommission (message names the argument).

The payments, users and ledger_entries rows come from plain SQL in conftest.py,
so these tests use no other module's classes or services.
"""

import ast
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

import app.modules.fees_commissions as fees_commissions
from app.config import RULES
from app.modules.fees_commissions import (
    Commission,
    CommissionAlreadyRecorded,
    FeesCommissionsError,
    InvalidCommission,
    record_commission,
)

CREDITED_AT = datetime(2026, 12, 15, 12, 30, tzinfo=UTC)
COMMISSION = Decimal("1.00")
MODULE_DIR = Path(__file__).resolve().parents[1]


def record(session, paid, **overrides):
    """Call record_commission for a seeded agent payment; overrides replace arguments."""
    arguments = {
        "payment_id": paid.payment_id,
        "agent_id": paid.agent_id,
        "ledger_entry_id": paid.ledger_entry_id,
        "amount": COMMISSION,
        "credited_at": CREDITED_AT,
    }
    arguments.update(overrides)
    return record_commission(session, **arguments)


def stored_rows(session):
    """Every commissions row, read with plain SQL (no autoflush is involved)."""
    return session.execute(
        text(
            "SELECT payment_id, agent_id, ledger_entry_id, rate, amount, credited_at "
            "FROM commissions ORDER BY id"
        )
    ).all()


# ---------------------------------------------------------------- happy path


def test_stores_one_row_with_every_field(session, agent_payment):
    record(session, agent_payment, rate=Decimal("40.00"))

    rows = stored_rows(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.payment_id == agent_payment.payment_id
    assert row.agent_id == agent_payment.agent_id
    assert row.ledger_entry_id == agent_payment.ledger_entry_id
    assert row.rate == Decimal("40.00")
    assert row.amount == COMMISSION
    assert row.credited_at == CREDITED_AT


def test_returns_the_flushed_commission(session, agent_payment):
    commission = record(session, agent_payment)

    assert isinstance(commission, Commission)
    assert commission.id is not None  # only set by the flush
    assert commission.amount == COMMISSION


def test_default_rate_is_the_business_rule(session, agent_payment):
    record(session, agent_payment)

    assert stored_rows(session)[0].rate == RULES.agent_commission_rate


def test_does_not_commit(session, agent_payment, monkeypatch):
    def refuse_commit():
        raise AssertionError("record_commission must not commit; the caller commits")

    monkeypatch.setattr(session, "commit", refuse_commit)

    record(session, agent_payment)  # raises if it commits


def test_trailing_zeros_are_not_extra_places(session, agent_payment):
    record(session, agent_payment, amount=Decimal("1.000"), rate=Decimal("40.000"))

    row = stored_rows(session)[0]
    assert row.amount == Decimal("1.00")
    assert row.rate == Decimal("40.00")


@pytest.mark.parametrize("rate", ["0.00", "100.00"])
def test_rate_limits_are_allowed(session, agent_payment, rate):
    record(session, agent_payment, rate=Decimal(rate))

    assert stored_rows(session)[0].rate == Decimal(rate)


def test_arguments_after_session_are_keyword_only():
    with pytest.raises(TypeError):
        record_commission(None, 1, 2, 3, COMMISSION, CREDITED_AT)


# ---------------------------------------------------------------- duplicates


def test_second_commission_for_a_payment_is_refused(
    session, agent_payment, make_commission_credit
):
    record(session, agent_payment)
    another_credit = make_commission_credit(agent_payment.payment_id)

    with pytest.raises(CommissionAlreadyRecorded):
        record(session, agent_payment, ledger_entry_id=another_credit)

    assert len(stored_rows(session)) == 1


def test_ledger_row_used_by_another_commission_is_refused(
    session, agent_payment, make_agent_payment
):
    record(session, agent_payment)
    other_payment_id = make_agent_payment()

    with pytest.raises(CommissionAlreadyRecorded):
        record(session, agent_payment, payment_id=other_payment_id)

    assert len(stored_rows(session)) == 1


# ---------------------------------------------------------------- bad input

BAD_AMOUNTS = [
    pytest.param(Decimal("0.00"), id="zero"),
    pytest.param(Decimal("0"), id="zero-no-places"),
    pytest.param(Decimal("-1.00"), id="negative"),
    pytest.param(Decimal("1.005"), id="three-places"),
    pytest.param(Decimal("10000000000.00"), id="above-max"),
    pytest.param(Decimal("NaN"), id="nan"),
    pytest.param(Decimal("Infinity"), id="infinity"),
    pytest.param(1.0, id="float"),
    pytest.param(1, id="int"),
    pytest.param("1.00", id="str"),
    pytest.param(True, id="bool"),
    pytest.param(None, id="none"),
]


@pytest.mark.parametrize("amount", BAD_AMOUNTS)
def test_bad_amount_is_refused_and_nothing_is_written(session, agent_payment, amount):
    with pytest.raises(InvalidCommission, match="amount"):
        record(session, agent_payment, amount=amount)

    assert stored_rows(session) == []


BAD_RATES = [
    pytest.param(Decimal("-0.01"), id="negative"),
    pytest.param(Decimal("100.01"), id="above-100"),
    pytest.param(Decimal("40.005"), id="three-places"),
    pytest.param(Decimal("NaN"), id="nan"),
    pytest.param(40.0, id="float"),
    pytest.param(40, id="int"),
    pytest.param(None, id="none"),
]


@pytest.mark.parametrize("rate", BAD_RATES)
def test_bad_rate_is_refused_and_nothing_is_written(session, agent_payment, rate):
    with pytest.raises(InvalidCommission, match="rate"):
        record(session, agent_payment, rate=rate)

    assert stored_rows(session) == []


BAD_TIMES = [
    pytest.param(datetime(2026, 12, 15, 12, 30), id="naive"),
    pytest.param(date(2026, 12, 15), id="date-only"),
    pytest.param("2026-12-15T12:30:00+00:00", id="str"),
    pytest.param(None, id="none"),
]


@pytest.mark.parametrize("credited_at", BAD_TIMES)
def test_bad_credited_at_is_refused_and_nothing_is_written(
    session, agent_payment, credited_at
):
    with pytest.raises(InvalidCommission, match="credited_at"):
        record(session, agent_payment, credited_at=credited_at)

    assert stored_rows(session) == []


def test_input_is_checked_before_the_duplicate_lookup(session, agent_payment):
    record(session, agent_payment)

    with pytest.raises(InvalidCommission):
        record(session, agent_payment, amount=Decimal("0.00"))


# ---------------------------------------------------------------- module rules


def test_new_errors_belong_to_this_module():
    assert issubclass(CommissionAlreadyRecorded, FeesCommissionsError)
    assert issubclass(InvalidCommission, FeesCommissionsError)


def test_public_interface_exports_the_new_names():
    for name in ("record_commission", "CommissionAlreadyRecorded", "InvalidCommission"):
        assert name in fees_commissions.__all__


def test_public_interface_exports_calculate_commission():
    """The payment flow imports it from the package, not from commission_calculator."""
    assert "calculate_commission" in fees_commissions.__all__
    assert fees_commissions.calculate_commission(Decimal("2.50")) == Decimal("1.00")


def test_module_code_imports_no_other_module():
    """Only the tests may touch other modules' tables; the module code never imports them."""
    own = "app.modules.fees_commissions"
    offenders = []
    for path in sorted(MODULE_DIR.rglob("*.py")):
        if "tests" in path.relative_to(MODULE_DIR).parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                if name.startswith("app.modules.") and not name.startswith(own):
                    offenders.append(f"{path.relative_to(MODULE_DIR)}: {name}")

    assert offenders == []
