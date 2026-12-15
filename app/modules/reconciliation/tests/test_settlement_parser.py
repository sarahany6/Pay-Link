"""parse_settlement_csv: a pure function, no database.

The file format agreed with Member 3 (mock biller):
  - UTF-8, comma separated, first line exactly "payment_reference,amount,status";
  - one payment per line; payment_reference not blank, at most 40 characters,
    and listed only once in the file;
  - amount is the bill amount without the fee, written with exactly 2
    decimals ("350.00"), above 0, at most 10 digits before the point
    (the column is NUMERIC(12,2));
  - status is exactly SUCCESS or FAILED;
  - a file with only the header is valid (the biller had no payments).
Any bad line refuses the whole file: InvalidSettlementFile lists every bad
line with its line number (the header is line 1).
"""

from decimal import Decimal

import pytest

from app.modules.reconciliation import (
    InvalidSettlementFile,
    SettlementRow,
    parse_settlement_csv,
)

from .conftest import HEADER, csv_text

D = Decimal


def errors_of(content):
    with pytest.raises(InvalidSettlementFile) as caught:
        parse_settlement_csv(content)
    return caught.value.errors


def test_a_valid_file_gives_one_row_per_line_in_order():
    rows = parse_settlement_csv(
        csv_text(("PL-0001", "350.00", "SUCCESS"), ("PL-0002", "12.50", "FAILED"))
    )

    assert rows == [
        SettlementRow(payment_reference="PL-0001", amount=D("350.00"), status="SUCCESS"),
        SettlementRow(payment_reference="PL-0002", amount=D("12.50"), status="FAILED"),
    ]


def test_amounts_are_exact_decimals_never_floats():
    (row,) = parse_settlement_csv(csv_text(("PL-0001", "0.10", "SUCCESS")))

    assert type(row.amount) is Decimal
    assert str(row.amount) == "0.10"


def test_a_row_cannot_be_changed():
    (row,) = parse_settlement_csv(csv_text(("PL-0001", "1.00", "SUCCESS")))

    with pytest.raises(AttributeError):
        row.status = "FAILED"


def test_a_header_only_file_is_valid_and_has_no_rows():
    assert parse_settlement_csv(HEADER + "\n") == []


def test_windows_line_endings_and_no_final_newline_are_accepted():
    content = HEADER + "\r\nPL-0001,350.00,SUCCESS\r\nPL-0002,1.00,FAILED"

    assert [row.payment_reference for row in parse_settlement_csv(content)] == [
        "PL-0001",
        "PL-0002",
    ]


def test_a_utf8_byte_order_mark_before_the_header_is_accepted():
    content = "\ufeff" + csv_text(("PL-0001", "350.00", "SUCCESS"))

    assert len(parse_settlement_csv(content)) == 1


@pytest.mark.parametrize(
    "content",
    ["", "\n", "reference,amount,status\n", "payment_reference,amount\n",
     "payment_reference,status,amount\n", "PAYMENT_REFERENCE,AMOUNT,STATUS\n"],
    ids=["empty", "blank-line", "wrong-name", "missing-column", "wrong-order",
         "upper-case"],
)
def test_a_missing_or_wrong_header_is_refused_on_line_1(content):
    errors = errors_of(content)

    assert len(errors) == 1
    assert errors[0].startswith("line 1:")


@pytest.mark.parametrize(
    "amount",
    ["350", "350.5", "350.000", "-5.00", "0.00", "abc", "", "1,000.00", "1e2",
     "NaN", "Infinity", " 350.00", "10000000000.00"],
    ids=["no-decimals", "one-decimal", "three-decimals", "negative", "zero",
         "text", "blank", "thousands-separator", "exponent", "nan", "infinity",
         "space", "too-big"],
)
def test_a_bad_amount_is_refused(amount):
    errors = errors_of(csv_text(("PL-0001", amount, "SUCCESS")))

    assert len(errors) == 1
    assert errors[0].startswith("line 2:")


def test_the_largest_amount_the_column_holds_is_accepted():
    (row,) = parse_settlement_csv(csv_text(("PL-0001", "9999999999.99", "SUCCESS")))

    assert row.amount == D("9999999999.99")


@pytest.mark.parametrize(
    "status", ["success", "Success", "OK", "PENDING", "", " SUCCESS"]
)
def test_a_status_other_than_success_or_failed_is_refused(status):
    errors = errors_of(csv_text(("PL-0001", "1.00", status)))

    assert len(errors) == 1
    assert errors[0].startswith("line 2:")


@pytest.mark.parametrize(
    "reference", ["", "   ", "P" * 41], ids=["empty", "spaces", "41-characters"]
)
def test_a_blank_or_too_long_reference_is_refused(reference):
    errors = errors_of(csv_text((reference, "1.00", "SUCCESS")))

    assert len(errors) == 1
    assert errors[0].startswith("line 2:")


def test_a_40_character_reference_is_accepted():
    (row,) = parse_settlement_csv(csv_text(("P" * 40, "1.00", "SUCCESS")))

    assert row.payment_reference == "P" * 40


@pytest.mark.parametrize(
    "line", ["PL-0001,1.00", "PL-0001,1.00,SUCCESS,extra", ""],
    ids=["two-columns", "four-columns", "blank-line-in-the-middle"],
)
def test_a_line_with_the_wrong_number_of_columns_is_refused(line):
    content = f"{HEADER}\n{line}\nPL-0002,1.00,SUCCESS\n"

    errors = errors_of(content)

    assert len(errors) == 1
    assert errors[0].startswith("line 2:")


def test_a_reference_listed_twice_is_refused_on_its_second_line():
    errors = errors_of(
        csv_text(
            ("PL-0001", "1.00", "SUCCESS"),
            ("PL-0002", "1.00", "SUCCESS"),
            ("PL-0001", "1.00", "FAILED"),
        )
    )

    assert len(errors) == 1
    assert errors[0].startswith("line 4:")
    assert "PL-0001" in errors[0]


def test_every_bad_line_is_reported_at_once_with_its_number():
    errors = errors_of(
        csv_text(
            ("PL-0001", "1.00", "SUCCESS"),
            ("PL-0002", "1.5", "SUCCESS"),
            ("PL-0003", "1.00", "DONE"),
            ("PL-0004", "1.00", "FAILED"),
            ("", "1.00", "FAILED"),
        )
    )

    assert [error.split(":")[0] for error in errors] == ["line 3", "line 4", "line 6"]


def test_the_error_message_lists_the_bad_lines():
    with pytest.raises(InvalidSettlementFile) as caught:
        parse_settlement_csv(csv_text(("PL-0001", "1.5", "SUCCESS")))

    assert "line 2:" in str(caught.value)
