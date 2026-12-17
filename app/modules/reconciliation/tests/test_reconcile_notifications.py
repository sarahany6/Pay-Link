"""Reconciliation tells the customer when it completes or fails an Unknown payment.

reconcile itself never commits, so it must not send an SMS for a change that
could still be rolled back. Agreed rules (smallest change):
  - reconcile(session, file_id, *, run_date=None, resolved=None): when a list
    is given, every payment reconcile completes or fails is appended to it as
    a frozen PaymentOutcome, in the order it was resolved. Without the list
    nothing changes for the existing callers.
  - run_nightly_reconciliation(session_factory, business_date, *, on_outcome=...)
    calls on_outcome for each resolved payment after that file's commit. A file
    that fails is rolled back and notifies nobody. An on_outcome that raises is
    logged and the run goes on.
"""

import itertools

import pytest
from sqlalchemy.orm import sessionmaker

import app.modules.reconciliation.nightly as nightly
from app.modules.payment_processing import PaymentOutcome
from app.modules.reconciliation import (
    import_settlement_file,
    reconcile,
    run_nightly_reconciliation,
)

from .conftest import BUSINESS_DATE, csv_text, state_of


@pytest.fixture
def session_factory(session):
    return sessionmaker(
        bind=session.bind,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )


@pytest.fixture
def add_file(session, world):
    """Import a settlement file listing the given rows and return its id."""
    names = itertools.count(1)

    def add(*rows):
        settlement_file = import_settlement_file(
            session,
            biller_id=world.biller_id,
            file_name=f"notify-{next(names)}.csv",
            business_date=BUSINESS_DATE,
            content=csv_text(*rows),
        )
        file_id = settlement_file.id
        session.commit()  # part of the outer test transaction, seen by the job
        return file_id

    return add


@pytest.fixture
def day(make_payment):
    """An Unknown listed SUCCESS, one listed FAILED, an unlisted one after 3
    re-queries (failed), one unlisted after 1 re-query (left Unknown) and a
    matched Completed payment (nothing to say)."""
    return {
        "success": make_payment("Unknown"),
        "failed": make_payment("Unknown"),
        "unlisted": make_payment("Unknown", requery_count=3),
        "too_early": make_payment("Unknown", requery_count=1),
        "matched": make_payment("Completed"),
    }


def rows_for(day):
    return (
        (day["success"].reference, "100.00", "SUCCESS"),
        (day["failed"].reference, "100.00", "FAILED"),
        (day["matched"].reference, "100.00", "SUCCESS"),
    )


# ---- reconcile(..., resolved=[]) -------------------------------------------------------
def test_reconcile_lists_every_payment_it_completed_or_failed(session, day, add_file):
    file_id = add_file(*rows_for(day))
    resolved = []

    reconcile(session, file_id, resolved=resolved)

    assert all(isinstance(outcome, PaymentOutcome) for outcome in resolved)
    assert [(o.reference, o.state) for o in resolved] == [
        (day["success"].reference, "Completed"),
        (day["failed"].reference, "Refunded"),
        (day["unlisted"].reference, "Refunded"),
    ]
    assert resolved[2].status_reason.startswith("not listed in settlement file")


def test_a_file_already_reconciled_resolves_and_lists_nothing(session, day, add_file):
    file_id = add_file(*rows_for(day))
    reconcile(session, file_id)
    resolved = []

    reconcile(session, file_id, resolved=resolved)

    assert resolved == []


# ---- run_nightly_reconciliation(..., on_outcome=...) -----------------------------------
def test_the_nightly_run_notifies_each_resolved_payment_after_the_commit(
    session, session_factory, day, add_file
):
    add_file(*rows_for(day))
    notified = []

    def on_outcome(outcome):
        with session_factory() as s:  # what a new session sees when the SMS goes out
            notified.append((outcome.reference, outcome.state, state_of(s, outcome.payment_id)))

    run_nightly_reconciliation(session_factory, BUSINESS_DATE, on_outcome=on_outcome)

    assert notified == [
        (day["success"].reference, "Completed", "Completed"),
        (day["failed"].reference, "Refunded", "Refunded"),
        (day["unlisted"].reference, "Refunded", "Refunded"),
    ]


def test_a_file_that_fails_is_rolled_back_and_notifies_nobody(
    session, session_factory, day, add_file, monkeypatch
):
    broken = add_file(*rows_for(day))
    notified = []

    def reconcile_failing(job_session, settlement_file_id, **kwargs):
        report = reconcile(job_session, settlement_file_id, **kwargs)  # resolves first
        if settlement_file_id == broken:
            raise RuntimeError("database went away")
        return report

    monkeypatch.setattr(nightly, "reconcile", reconcile_failing)

    run_nightly_reconciliation(session_factory, BUSINESS_DATE, on_outcome=notified.append)

    assert notified == []
    assert state_of(session, day["success"].id) == "Unknown"  # rolled back


def test_an_on_outcome_that_raises_does_not_stop_the_run(
    session, session_factory, day, add_file
):
    add_file(*rows_for(day))
    calls = []

    def broken(outcome):
        calls.append(outcome.reference)
        raise RuntimeError("SMS provider down")

    report_ids = run_nightly_reconciliation(session_factory, BUSINESS_DATE, on_outcome=broken)

    assert len(report_ids) == 1
    assert len(calls) == 3  # every resolved payment was still tried
    assert state_of(session, day["success"].id) == "Completed"


def test_the_nightly_run_without_on_outcome_still_works(session_factory, day, add_file):
    add_file(*rows_for(day))

    assert len(run_nightly_reconciliation(session_factory, BUSINESS_DATE)) == 1
