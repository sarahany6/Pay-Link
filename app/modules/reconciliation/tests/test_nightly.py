"""run_nightly_reconciliation(session_factory, business_date): what the
scheduler (app/scheduler.py) calls once a night. Its notifications are tested
in test_reconcile_notifications.py.

Agreed rules:
  - Every settlement file of that business date that has no report yet is
    reconciled, lowest file id first, each in its own session committed on
    its own.
  - A file that fails is logged (ERROR, with its id) and skipped: its session
    is rolled back, so it has no report, and the other files still run.
  - It returns the ids of the reports it wrote, in file order. Files of other
    dates and files that already have a report are left alone.
"""

import itertools
import logging
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import app.modules.reconciliation as reconciliation
import app.modules.reconciliation.nightly as nightly
from app.modules.reconciliation import (
    import_settlement_file,
    reconcile,
    run_nightly_reconciliation,
)

from .conftest import BUSINESS_DATE, count_rows, csv_text

OTHER_DATE = date(2026, 12, 13)


@pytest.fixture
def session_factory(session):
    """Sessions on the test connection, as SessionLocal gives the real job."""
    return sessionmaker(
        bind=session.bind,
        join_transaction_mode="create_savepoint",
        autoflush=False,
        expire_on_commit=False,
    )


@pytest.fixture
def add_file(session, world):
    """Import an empty settlement file (header only) and return its id."""
    names = itertools.count(1)

    def add(*, biller_id=None, business_date=BUSINESS_DATE):
        settlement_file = import_settlement_file(
            session,
            biller_id=biller_id or world.biller_id,
            file_name=f"settlement-{next(names)}.csv",
            business_date=business_date,
            content=csv_text(),
        )
        file_id = settlement_file.id
        session.commit()  # part of the outer test transaction, seen by the job
        return file_id

    return add


def report_id_of(session, file_id):
    return session.execute(
        text("SELECT id FROM reconciliation_reports WHERE settlement_file_id = :id"),
        {"id": file_id},
    ).scalar_one_or_none()


def test_run_nightly_reconciliation_is_exported_from_the_package():
    assert "run_nightly_reconciliation" in reconciliation.__all__


def test_every_file_of_the_date_is_reconciled_and_committed(
    session, session_factory, world, add_file
):
    electroco = add_file()
    aquaco = add_file(biller_id=world.other_biller_id)

    report_ids = run_nightly_reconciliation(session_factory, BUSINESS_DATE)

    assert report_ids == [report_id_of(session, electroco), report_id_of(session, aquaco)]
    assert None not in report_ids


def test_files_of_other_dates_and_files_already_reconciled_are_left_alone(
    session, session_factory, add_file
):
    done = add_file()
    reconcile(session, done)
    session.commit()
    other_day = add_file(business_date=OTHER_DATE)
    todo = add_file()

    report_ids = run_nightly_reconciliation(session_factory, BUSINESS_DATE)

    assert report_ids == [report_id_of(session, todo)]
    assert report_id_of(session, other_day) is None
    assert count_rows(session, "reconciliation_reports", settlement_file_id=done) == 1


def test_a_file_that_fails_is_logged_rolled_back_and_skipped(
    session, session_factory, add_file, monkeypatch, caplog
):
    broken = add_file()
    fine = add_file()

    def reconcile_failing_for_broken(job_session, settlement_file_id, **kwargs):
        report = reconcile(job_session, settlement_file_id, **kwargs)
        if settlement_file_id == broken:
            raise RuntimeError("database went away")  # after the report was written
        return report

    monkeypatch.setattr(nightly, "reconcile", reconcile_failing_for_broken)

    with caplog.at_level(logging.ERROR, logger=nightly.__name__):
        report_ids = run_nightly_reconciliation(session_factory, BUSINESS_DATE)

    assert report_ids == [report_id_of(session, fine)]
    assert report_id_of(session, broken) is None  # its report was rolled back
    errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert any(str(broken) in message for message in errors)


def test_no_files_for_the_date_gives_an_empty_list(session_factory, world):
    assert run_nightly_reconciliation(session_factory, BUSINESS_DATE) == []
