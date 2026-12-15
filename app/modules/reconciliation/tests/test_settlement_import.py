"""import_settlement_file: parse the CSV, then store the file and its lines.

The file is parsed completely before anything is written, so a bad file
stores nothing. (biller_id, file_name) is UNIQUE in settlement_files; a second
import of the same name for the same biller raises
SettlementFileAlreadyImported and stores nothing (the first copy is kept,
because the second one may have different content). Nothing is committed: the
caller commits or rolls back.
"""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.modules.reconciliation import (
    InvalidSettlementFile,
    SettlementFile,
    SettlementFileAlreadyImported,
    SettlementLine,
    import_settlement_file,
)

from .conftest import BUSINESS_DATE, HEADER, count_rows, csv_text

D = Decimal
FILE_NAME = "electroco_settlement_20261214.csv"
TWO_LINES = csv_text(("PL-0001", "350.00", "SUCCESS"), ("PL-0002", "12.50", "FAILED"))


def stored_lines(session, settlement_file_id):
    return [
        (line.payment_reference, line.amount, line.status)
        for line in session.scalars(
            select(SettlementLine)
            .where(SettlementLine.settlement_file_id == settlement_file_id)
            .order_by(SettlementLine.id)
        )
    ]


def do_import(session, biller_id, content=TWO_LINES, file_name=FILE_NAME):
    return import_settlement_file(
        session,
        biller_id=biller_id,
        file_name=file_name,
        business_date=BUSINESS_DATE,
        content=content,
    )


def test_the_file_and_its_lines_are_stored_in_file_order(session, world):
    settlement_file = do_import(session, world.biller_id)

    stored = session.get(SettlementFile, settlement_file.id)
    assert stored.biller_id == world.biller_id
    assert stored.file_name == FILE_NAME
    assert stored.business_date == BUSINESS_DATE
    assert stored_lines(session, settlement_file.id) == [
        ("PL-0001", D("350.00"), "SUCCESS"),
        ("PL-0002", D("12.50"), "FAILED"),
    ]


def test_received_at_is_set_with_a_time_zone(session, world):
    settlement_file = do_import(session, world.biller_id)

    assert isinstance(settlement_file.received_at, datetime)
    assert settlement_file.received_at.tzinfo is not None


def test_a_header_only_file_is_stored_without_lines(session, world):
    settlement_file = do_import(session, world.biller_id, content=HEADER + "\n")

    assert count_rows(session, "settlement_files") == 1
    assert stored_lines(session, settlement_file.id) == []


def test_a_file_with_a_bad_row_is_refused_and_nothing_is_stored(session, world):
    content = csv_text(("PL-0001", "350.00", "SUCCESS"), ("PL-0002", "12.5", "FAILED"))

    with pytest.raises(InvalidSettlementFile) as caught:
        do_import(session, world.biller_id, content=content)

    assert caught.value.errors[0].startswith("line 3:")
    assert count_rows(session, "settlement_files") == 0
    assert count_rows(session, "settlement_lines") == 0


@pytest.mark.parametrize("file_name", ["", "   ", "f" * 151])
def test_a_blank_or_too_long_file_name_is_refused_and_nothing_is_stored(
    session, world, file_name
):
    with pytest.raises(InvalidSettlementFile):
        do_import(session, world.biller_id, file_name=file_name)

    assert count_rows(session, "settlement_files") == 0


def test_the_same_file_imported_twice_is_refused_and_the_first_copy_is_kept(
    session, world
):
    first = do_import(session, world.biller_id)
    other_content = csv_text(("PL-9999", "1.00", "SUCCESS"))

    with pytest.raises(SettlementFileAlreadyImported):
        do_import(session, world.biller_id, content=other_content)

    # the session is still usable (the failed insert was only a savepoint)
    assert count_rows(session, "settlement_files") == 1
    assert stored_lines(session, first.id) == [
        ("PL-0001", D("350.00"), "SUCCESS"),
        ("PL-0002", D("12.50"), "FAILED"),
    ]


def test_the_same_file_name_from_another_biller_is_a_different_file(session, world):
    do_import(session, world.biller_id)
    do_import(session, world.other_biller_id)

    assert count_rows(session, "settlement_files") == 2
    assert count_rows(session, "settlement_lines") == 4
