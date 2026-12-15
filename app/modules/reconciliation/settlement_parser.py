"""parse_settlement_csv: turn a biller's settlement CSV into checked rows.

A pure function: no database, no clock. The format agreed with Member 3:
  - UTF-8 text, comma separated, first line exactly
    "payment_reference,amount,status" (a UTF-8 byte order mark before it is
    accepted, because Excel writes one);
  - one payment per line; payment_reference not blank, no spaces around it,
    at most 40 characters (the column size), listed only once in the file;
  - amount is the bill amount without the fee: ASCII digits, a point and
    exactly 2 decimals ("350.00"), above 0, at most 10 digits before the
    point (NUMERIC(12,2)). It is turned into a Decimal from the text, never
    through a float;
  - status is exactly SUCCESS or FAILED;
  - a file with only the header is valid (the biller had no payments).
The whole file is checked; if any line is bad, InvalidSettlementFile lists
every bad line with its number and no row is returned.
"""

import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal

from app.modules.reconciliation.exceptions import InvalidSettlementFile

HEADER = ["payment_reference", "amount", "status"]
SUCCESS = "SUCCESS"
FAILED = "FAILED"
STATUSES = (SUCCESS, FAILED)
MAX_REFERENCE_LENGTH = 40  # settlement_lines.payment_reference VARCHAR(40)
# [0-9], not \d: \d also matches non-ASCII digits, which Decimal would accept.
AMOUNT_PATTERN = re.compile(r"[0-9]{1,10}\.[0-9]{2}")
BYTE_ORDER_MARK = "\ufeff"


@dataclass(frozen=True)
class SettlementRow:
    payment_reference: str
    amount: Decimal
    status: str


def _reference_problem(reference: str) -> str | None:
    if not reference.strip():
        return "payment_reference is blank"
    if reference != reference.strip():
        return "payment_reference has spaces around it"
    if len(reference) > MAX_REFERENCE_LENGTH:
        return f"payment_reference is longer than {MAX_REFERENCE_LENGTH} characters"
    return None


def _amount_problem(text: str) -> str | None:
    if not AMOUNT_PATTERN.fullmatch(text):
        return f"amount {text!r} must be digits with exactly 2 decimals, e.g. 350.00"
    if Decimal(text) <= 0:
        return f"amount {text} must be above 0"
    return None


def _status_problem(status: str) -> str | None:
    if status not in STATUSES:
        return f"status {status!r} must be SUCCESS or FAILED"
    return None


def _duplicate_problem(reference: str, first_line_of: dict[str, int]) -> str | None:
    if reference in first_line_of:
        return (
            f"payment_reference {reference} is already listed on line "
            f"{first_line_of[reference]}"
        )
    return None


def parse_settlement_csv(content: str) -> list[SettlementRow]:
    """Check every line of the file and return one SettlementRow per payment.

    Raises InvalidSettlementFile (with all the problems) if anything is wrong.
    """
    if content.startswith(BYTE_ORDER_MARK):
        content = content[len(BYTE_ORDER_MARK):]
    reader = csv.reader(io.StringIO(content, newline=""))
    if next(reader, None) != HEADER:
        raise InvalidSettlementFile(
            [f"line 1: the header must be exactly {','.join(HEADER)}"]
        )

    rows: list[SettlementRow] = []
    errors: list[str] = []
    first_line_of: dict[str, int] = {}  # reference -> line it was first listed on
    for fields in reader:
        number = reader.line_num
        if len(fields) != len(HEADER):
            errors.append(
                f"line {number}: expected {len(HEADER)} columns, found {len(fields)}"
            )
            continue
        reference, amount_text, status = fields
        problems = [
            problem
            for problem in (
                _reference_problem(reference),
                _amount_problem(amount_text),
                _status_problem(status),
                _duplicate_problem(reference, first_line_of),
            )
            if problem is not None
        ]
        if reference.strip():  # a blank reference is never "already listed"
            first_line_of.setdefault(reference, number)
        if problems:
            errors.append(f"line {number}: " + "; ".join(problems))
        else:
            rows.append(SettlementRow(reference, Decimal(amount_text), status))

    if errors:
        raise InvalidSettlementFile(errors)
    return rows
