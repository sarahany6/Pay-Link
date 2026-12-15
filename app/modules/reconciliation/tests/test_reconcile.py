"""reconcile: compare one imported settlement file with PayLink's payments.

Agreed rules (see the phase-1 notes in the chat):
  - SUCCESS matches Completed; FAILED matches Failed, Refunded or Rejected.
  - A matched line whose amount differs from bill_amount is a StatusMismatch
    with settlement_status "<STATUS> amount=<file amount>", and the payment
    is not touched (option (a): the three difference types are kept).
  - MissingInPayLink: the file lists a reference PayLink does not have, or
    one that belongs to another biller's payment. payment_id and
    paylink_state stay NULL.
  - MissingInSettlement: a Completed or Unknown payment of the file's biller,
    created on the business date in Cairo time, that the file does not list.
  - StatusMismatch: any other (file status, PayLink state) pair, including
    hard case 7 (SUCCESS against Failed, Refunded or Rejected).
  - An Unknown payment listed SUCCESS is completed; one listed FAILED is
    failed (hold released, then Refunded). No difference row is written for
    either: the file resolves them.
  - An Unknown payment not listed is failed only when its re-queries are
    used up (requery_count >= 3); otherwise it stays Unknown. Both cases get
    a MissingInSettlement row with paylink_state "Unknown".
  - paylink_state is the state reconciliation found, before acting.
  - Running reconcile again on the same file returns the first report and
    writes nothing.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.modules.reconciliation import (
    ReconciliationDifference,
    ReconciliationReport,
    SettlementFileNotFound,
    import_settlement_file,
    reconcile,
)

from .conftest import (
    BUSINESS_DATE,
    CAIRO,
    FEE,
    RUN_DATE,
    START_BALANCE,
    count_rows,
    csv_text,
    history_triggers,
    state_of,
    status_reason_of,
)

D = Decimal
FILE_NAME = "electroco_settlement_20261214.csv"
HELD = D("100.00") + FEE  # bill + fee of a default payment
TRIGGER = "reconciliation"


def import_file(session, world, *rows, biller_id=None):
    return import_settlement_file(
        session,
        biller_id=biller_id or world.biller_id,
        file_name=FILE_NAME,
        business_date=BUSINESS_DATE,
        content=csv_text(*rows),
    )


def run(session, settlement_file):
    return reconcile(session, settlement_file.id, run_date=RUN_DATE)


def differences(session, report):
    """(type, payment_id, reference, paylink_state, settlement_status) rows."""
    return [
        (d.difference_type, d.payment_id, d.payment_reference, d.paylink_state,
         d.settlement_status)
        for d in session.scalars(
            select(ReconciliationDifference)
            .where(ReconciliationDifference.reconciliation_report_id == report.id)
            .order_by(ReconciliationDifference.id)
        )
    ]


def money_rows(session, payment_id):
    """Ledger rows and audit records of the payment (anything a settle/release writes)."""
    return (
        count_rows(session, "ledger_entries", payment_id=payment_id),
        count_rows(session, "audit_records", payment_id=payment_id),
    )


# ---- the report itself ---------------------------------------------------------------
def test_one_report_is_written_for_the_file(session, world):
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    stored = session.get(ReconciliationReport, report.id)
    assert stored.settlement_file_id == settlement_file.id
    assert stored.run_date == RUN_DATE
    assert stored.generated_at.tzinfo is not None
    assert count_rows(session, "reconciliation_reports") == 1


def test_matching_lines_write_no_difference(session, world, make_payment):
    completed = make_payment("Completed")
    refunded = make_payment("Refunded")
    rejected = make_payment("Rejected")
    failed = make_payment("Failed")
    settlement_file = import_file(
        session,
        world,
        (completed.reference, "100.00", "SUCCESS"),
        (refunded.reference, "100.00", "FAILED"),
        (rejected.reference, "100.00", "FAILED"),
        (failed.reference, "100.00", "FAILED"),
    )

    report = run(session, settlement_file)

    assert differences(session, report) == []


def test_an_unknown_file_id_raises_settlement_file_not_found(session, world):
    with pytest.raises(SettlementFileNotFound):
        reconcile(session, 999_999, run_date=RUN_DATE)

    assert count_rows(session, "reconciliation_reports") == 0


# ---- MissingInPayLink ----------------------------------------------------------------
def test_a_reference_paylink_does_not_have_is_missing_in_paylink(session, world):
    settlement_file = import_file(session, world, ("PL-NOT-OURS", "50.00", "SUCCESS"))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("MissingInPayLink", None, "PL-NOT-OURS", None, "SUCCESS"),
    ]


def test_a_reference_of_another_billers_payment_is_missing_in_paylink(
    session, world, make_payment
):
    aquaco = make_payment("Completed", biller_service_id=world.other_service_id)
    settlement_file = import_file(session, world, (aquaco.reference, "100.00", "SUCCESS"))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("MissingInPayLink", None, aquaco.reference, None, "SUCCESS"),
    ]
    assert state_of(session, aquaco.id) == "Completed"


def test_a_listed_payment_from_another_day_is_matched_not_missing(
    session, world, make_payment
):
    yesterday = make_payment(
        "Completed", created_at=datetime(2026, 12, 13, 12, 0, tzinfo=CAIRO)
    )
    settlement_file = import_file(
        session, world, (yesterday.reference, "100.00", "SUCCESS")
    )

    report = run(session, settlement_file)

    assert differences(session, report) == []


# ---- MissingInSettlement -------------------------------------------------------------
def test_a_completed_payment_not_listed_is_missing_in_settlement(
    session, world, make_payment
):
    completed = make_payment("Completed")
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("MissingInSettlement", completed.id, completed.reference, "Completed", None),
    ]
    assert state_of(session, completed.id) == "Completed"


@pytest.mark.parametrize(
    "state", ["Initiated", "FundsHeld", "SentToBiller", "Failed", "Refunded", "Rejected"]
)
def test_a_payment_in_another_state_not_listed_is_not_missing(
    session, world, make_payment, state
):
    make_payment(state)
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    assert differences(session, report) == []


def test_a_payment_of_another_biller_is_not_missing(session, world, make_payment):
    make_payment("Completed", biller_service_id=world.other_service_id)
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    assert differences(session, report) == []


@pytest.mark.parametrize(
    "created_at, counted",
    [
        # 00:00 on the 14th in Cairo is the first moment of the business date
        (datetime(2026, 12, 14, 0, 0, tzinfo=CAIRO), True),
        # 00:30 Cairo on the 14th is 22:30 UTC on the 13th: still the 14th in Cairo
        (datetime(2026, 12, 14, 0, 30, tzinfo=CAIRO), True),
        (datetime(2026, 12, 14, 23, 59, 59, tzinfo=CAIRO), True),
        # 00:30 Cairo on the 15th is 22:30 UTC on the 14th: already the 15th in Cairo
        (datetime(2026, 12, 15, 0, 30, tzinfo=CAIRO), False),
        (datetime(2026, 12, 13, 23, 59, 59, tzinfo=CAIRO), False),
    ],
    ids=["midnight", "cairo-day-utc-day-before", "last-second", "next-cairo-day",
         "day-before"],
)
def test_the_business_date_is_the_cairo_day(
    session, world, make_payment, created_at, counted
):
    payment = make_payment("Completed", created_at=created_at)
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    found = [row[1] for row in differences(session, report)]
    assert found == ([payment.id] if counted else [])


# ---- StatusMismatch (hard case 7 and the rest) ---------------------------------------
@pytest.mark.parametrize("state", ["Failed", "Refunded", "Rejected"])
def test_hard_case_7_success_for_a_failed_payment_is_flagged_for_support(
    session, world, make_payment, state
):
    payment = make_payment(state)
    before = money_rows(session, payment.id)
    settlement_file = import_file(session, world, (payment.reference, "100.00", "SUCCESS"))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("StatusMismatch", payment.id, payment.reference, state, "SUCCESS"),
    ]
    stored = session.scalars(select(ReconciliationDifference)).one()
    assert stored.reviewed is False  # waiting for support
    assert state_of(session, payment.id) == state  # never changed by reconciliation
    assert money_rows(session, payment.id) == before


def test_failed_for_a_completed_payment_is_a_status_mismatch(
    session, world, make_payment
):
    payment = make_payment("Completed")
    before = money_rows(session, payment.id)
    settlement_file = import_file(session, world, (payment.reference, "100.00", "FAILED"))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("StatusMismatch", payment.id, payment.reference, "Completed", "FAILED"),
    ]
    assert state_of(session, payment.id) == "Completed"
    assert money_rows(session, payment.id) == before


@pytest.mark.parametrize("status", ["SUCCESS", "FAILED"])
@pytest.mark.parametrize("state", ["Initiated", "FundsHeld", "SentToBiller"])
def test_a_payment_not_yet_answered_is_a_status_mismatch_and_left_alone(
    session, world, make_payment, balances, state, status
):
    payment = make_payment(state)
    before = (money_rows(session, payment.id), balances())
    settlement_file = import_file(session, world, (payment.reference, "100.00", status))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("StatusMismatch", payment.id, payment.reference, state, status),
    ]
    assert state_of(session, payment.id) == state
    assert (money_rows(session, payment.id), balances()) == before


# ---- amounts ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "state, status", [("Completed", "SUCCESS"), ("Refunded", "FAILED")]
)
def test_a_different_amount_is_a_status_mismatch_with_the_file_amount(
    session, world, make_payment, state, status
):
    payment = make_payment(state)
    settlement_file = import_file(session, world, (payment.reference, "99.00", status))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("StatusMismatch", payment.id, payment.reference, state,
         f"{status} amount=99.00"),
    ]


def test_the_fee_is_not_part_of_the_compared_amount(session, world, make_payment):
    payment = make_payment("Completed")
    settlement_file = import_file(session, world, (payment.reference, "102.50", "SUCCESS"))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("StatusMismatch", payment.id, payment.reference, "Completed",
         "SUCCESS amount=102.50"),
    ]


@pytest.mark.parametrize("status", ["SUCCESS", "FAILED"])
def test_an_unknown_payment_with_a_different_amount_stays_unknown_for_support(
    session, world, make_payment, balances, status
):
    payment = make_payment("Unknown")
    settlement_file = import_file(session, world, (payment.reference, "99.00", status))

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("StatusMismatch", payment.id, payment.reference, "Unknown",
         f"{status} amount=99.00"),
    ]
    assert state_of(session, payment.id) == "Unknown"
    assert balances() == (START_BALANCE - HELD, HELD)  # the hold is kept


# ---- Unknown payments resolved by the file ---------------------------------------------
def test_an_unknown_payment_listed_success_completes_once(
    session, world, make_payment, balances
):
    payment = make_payment("Unknown")
    settlement_file = import_file(session, world, (payment.reference, "100.00", "SUCCESS"))

    report = run(session, settlement_file)

    assert differences(session, report) == []
    assert state_of(session, payment.id) == "Completed"
    assert balances() == (START_BALANCE - HELD, D("0.00"))  # settled, nothing held
    assert count_rows(session, "ledger_entries", payment_id=payment.id,
                      entry_type="Charge") == 1
    assert count_rows(session, "audit_records", payment_id=payment.id,
                      action="SettleFunds") == 1
    assert history_triggers(session, payment.id)[-1] == ("Completed", TRIGGER)


def test_an_unknown_payment_listed_failed_is_failed_and_its_hold_released_once(
    session, world, make_payment, balances
):
    payment = make_payment("Unknown")
    settlement_file = import_file(session, world, (payment.reference, "100.00", "FAILED"))

    report = run(session, settlement_file)

    assert differences(session, report) == []
    assert state_of(session, payment.id) == "Refunded"
    assert balances() == (START_BALANCE, D("0.00"))
    assert count_rows(session, "audit_records", payment_id=payment.id,
                      action="ReleaseFunds") == 1
    assert FILE_NAME in status_reason_of(session, payment.id)
    assert history_triggers(session, payment.id)[-2:] == [
        ("Failed", TRIGGER),
        ("Refunded", TRIGGER),
    ]


# ---- Unknown payments not listed in the file -------------------------------------------
@pytest.mark.parametrize("requery_count", [3, 4])
def test_an_unknown_payment_not_listed_after_its_requeries_fails_once(
    session, world, make_payment, balances, requery_count
):
    payment = make_payment("Unknown", requery_count=requery_count)
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("MissingInSettlement", payment.id, payment.reference, "Unknown", None),
    ]
    assert state_of(session, payment.id) == "Refunded"
    assert balances() == (START_BALANCE, D("0.00"))
    assert count_rows(session, "audit_records", payment_id=payment.id,
                      action="ReleaseFunds") == 1
    assert FILE_NAME in status_reason_of(session, payment.id)
    assert history_triggers(session, payment.id)[-2:] == [
        ("Failed", TRIGGER),
        ("Refunded", TRIGGER),
    ]


@pytest.mark.parametrize("requery_count", [0, 2])
def test_an_unknown_payment_not_listed_with_requeries_left_stays_unknown(
    session, world, make_payment, balances, requery_count
):
    payment = make_payment("Unknown", requery_count=requery_count)
    before = money_rows(session, payment.id)
    settlement_file = import_file(session, world)

    report = run(session, settlement_file)

    assert differences(session, report) == [
        ("MissingInSettlement", payment.id, payment.reference, "Unknown", None),
    ]
    assert state_of(session, payment.id) == "Unknown"
    assert balances() == (START_BALANCE - HELD, HELD)
    assert money_rows(session, payment.id) == before


# ---- running twice ---------------------------------------------------------------------
def test_running_reconcile_twice_writes_nothing_the_second_time(
    session, world, make_payment, balances
):
    to_complete = make_payment("Unknown")
    to_fail = make_payment("Unknown", requery_count=3)
    make_payment("Completed")
    settlement_file = import_file(
        session,
        world,
        (to_complete.reference, "100.00", "SUCCESS"),
        ("PL-NOT-OURS", "5.00", "FAILED"),
    )
    first = run(session, settlement_file)
    after_first = (
        count_rows(session, "reconciliation_reports"),
        count_rows(session, "reconciliation_differences"),
        count_rows(session, "ledger_entries"),
        count_rows(session, "audit_records"),
        count_rows(session, "payment_state_changes"),
        balances(),
    )

    second = run(session, settlement_file)

    assert second.id == first.id
    assert (
        count_rows(session, "reconciliation_reports"),
        count_rows(session, "reconciliation_differences"),
        count_rows(session, "ledger_entries"),
        count_rows(session, "audit_records"),
        count_rows(session, "payment_state_changes"),
        balances(),
    ) == after_first
    assert after_first[1] == 3  # MissingInPayLink + 2 MissingInSettlement
    assert state_of(session, to_complete.id) == "Completed"
    assert state_of(session, to_fail.id) == "Refunded"


def test_a_mixed_file_gives_each_difference_once(session, world, make_payment):
    hard_case_7 = make_payment("Refunded")
    not_listed = make_payment("Completed")
    matched = make_payment("Completed")
    settlement_file = import_file(
        session,
        world,
        (matched.reference, "100.00", "SUCCESS"),
        ("PL-NOT-OURS", "5.00", "SUCCESS"),
        (hard_case_7.reference, "100.00", "SUCCESS"),
    )

    report = run(session, settlement_file)

    assert sorted(differences(session, report), key=lambda row: row[0]) == [
        ("MissingInPayLink", None, "PL-NOT-OURS", None, "SUCCESS"),
        ("MissingInSettlement", not_listed.id, not_listed.reference, "Completed", None),
        ("StatusMismatch", hard_case_7.id, hard_case_7.reference, "Refunded", "SUCCESS"),
    ]
