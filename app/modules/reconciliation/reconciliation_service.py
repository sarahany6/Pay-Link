"""reconcile: compare one imported settlement file with PayLink's payments.

One report per file. Every line is matched to a PayLink payment by reference:
  - SUCCESS matches Completed; FAILED matches Failed, Refunded or Rejected
    (fail_payment moves Failed on to Refunded at once, and a Rejected payment
    never reached the biller).
  - A line PayLink has no payment for, or whose payment belongs to another
    biller, is MissingInPayLink.
  - A line whose amount differs from the payment's bill_amount (the fee is
    PayLink's, the biller never gets it) is a StatusMismatch with
    settlement_status "<STATUS> amount=<file amount>", and the payment is
    not touched: the three difference types are kept and support decides.
  - An Unknown payment listed SUCCESS is completed, one listed FAILED is
    failed (hold released, then Refunded); the file resolves them, so no
    difference row is written.
  - Any other pair is a StatusMismatch, including hard case 7: the file says
    SUCCESS for a payment PayLink has as Failed, Refunded or Rejected.
Then every Completed or Unknown payment of the biller created on the business
date (the Cairo day) that the file does not list is MissingInSettlement. Such
an Unknown payment is failed only when its re-queries are used up; before
that, the biller may still have it (sent after its cutoff), so it stays
Unknown for support.

paylink_state is the state reconciliation found, before acting. Reconciliation
uses other modules only through their package interface: it reads payments as
PaymentSummary copies and changes them only with complete_payment and
fail_payment, which lock the payment and let the first event win.

The settlement file row is locked first, so two runs on the same file wait
for each other; a second run returns the first report and writes nothing.
Nothing is committed here: the caller commits or rolls back. That is also why
reconcile never notifies anyone: it only lists the payments it completed or
failed (the `resolved` argument), and the caller notifies after its commit.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import RULES
from app.modules.biller_catalog import service_ids_for_biller
from app.modules.payment_processing import (
    InvalidTransition,
    Payment,
    PaymentOutcome,
    PaymentSummary,
    complete_payment,
    fail_payment,
    get_payments_by_references,
    list_payments_for_services,
    outcome_of,
)
from app.modules.reconciliation.exceptions import SettlementFileNotFound
from app.modules.reconciliation.models import (
    ReconciliationDifference,
    ReconciliationReport,
    SettlementFile,
    SettlementLine,
)
from app.modules.reconciliation.settlement_parser import FAILED, SUCCESS

CAIRO = ZoneInfo("Africa/Cairo")
TRIGGER = "reconciliation"  # trigger_source / audit "who" of every outcome
MISSING_IN_PAYLINK = "MissingInPayLink"
MISSING_IN_SETTLEMENT = "MissingInSettlement"
STATUS_MISMATCH = "StatusMismatch"
UNKNOWN = "Unknown"
MATCHING_STATES = {
    SUCCESS: {"Completed"},
    FAILED: {"Failed", "Refunded", "Rejected"},
}
EXPECTED_IN_FILE = ("Completed", "Unknown")
# 1st, 2nd and 3rd re-query, then the payment waits for reconciliation.
MAX_REQUERIES = len(RULES.requery_delays_minutes)


def today_in_cairo() -> date:
    """The default run_date of a report (the routes' get_today uses it too)."""
    return datetime.now(CAIRO).date()


def _cairo_day(business_date: date) -> tuple[datetime, datetime]:
    """[start, end) of the business date in Cairo time (summer time included)."""
    start = datetime.combine(business_date, time.min, tzinfo=CAIRO)
    end = datetime.combine(business_date + timedelta(days=1), time.min, tzinfo=CAIRO)
    return start, end


class _Run:
    """One reconciliation of one file: the report and the difference rows."""

    def __init__(
        self,
        session: Session,
        settlement_file: SettlementFile,
        report: ReconciliationReport,
        resolved: list[PaymentOutcome] | None,
    ) -> None:
        self.session = session
        self.file = settlement_file
        self.report = report
        self.resolved = resolved

    def note_resolved(self, payment: Payment) -> None:
        """Remember a payment this run completed or failed, for the caller."""
        if self.resolved is not None:
            self.resolved.append(outcome_of(payment))

    def flag(
        self,
        difference_type: str,
        reference: str,
        *,
        payment: PaymentSummary | None = None,
        settlement_status: str | None = None,
    ) -> None:
        """Add one difference row (written by the next flush)."""
        self.session.add(
            ReconciliationDifference(
                reconciliation_report_id=self.report.id,
                difference_type=difference_type,
                payment_reference=reference,
                payment_id=None if payment is None else payment.id,
                paylink_state=None if payment is None else payment.state,
                settlement_status=settlement_status,
            )
        )

    def check_line(self, line: SettlementLine, payment: PaymentSummary) -> None:
        """Compare one listed payment; resolve it if it is Unknown."""
        if line.amount != payment.bill_amount:
            status = f"{line.status} amount={line.amount}"
            self.flag(
                STATUS_MISMATCH, line.payment_reference, payment=payment,
                settlement_status=status,
            )
        elif payment.state == UNKNOWN:
            self.resolve_unknown(line, payment)
        elif payment.state not in MATCHING_STATES[line.status]:
            self.flag(
                STATUS_MISMATCH, line.payment_reference, payment=payment,
                settlement_status=line.status,
            )

    def resolve_unknown(self, line: SettlementLine, payment: PaymentSummary) -> None:
        """Apply the file's answer. If another event won the race, compare again."""
        try:
            if line.status == SUCCESS:
                completed = complete_payment(self.session, payment.id, trigger_source=TRIGGER)
                self.note_resolved(completed.payment)
            else:
                self.fail(payment, f"listed as FAILED in settlement file {self.file.file_name}")
        except InvalidTransition:  # it left Unknown after we read it
            current = get_payments_by_references(self.session, [payment.reference])
            self.check_line(line, current[payment.reference])

    def fail_unlisted_unknown(self, payment: PaymentSummary) -> None:
        try:
            self.fail(payment, f"not listed in settlement file {self.file.file_name}")
        except InvalidTransition:  # another event resolved it first: it wins
            pass

    def fail(self, payment: PaymentSummary, reason: str) -> None:
        """Fail the payment (hold released once, then Refunded); reason goes to the SMS."""
        failed = fail_payment(self.session, payment.id, trigger_source=TRIGGER, reason=reason)
        self.note_resolved(failed)


def _lock_file(session: Session, settlement_file_id: int) -> SettlementFile:
    settlement_file = session.scalars(
        select(SettlementFile)
        .where(SettlementFile.id == settlement_file_id)
        .with_for_update()
    ).first()
    if settlement_file is None:
        raise SettlementFileNotFound(f"settlement file {settlement_file_id} not found")
    return settlement_file


def reconcile(
    session: Session,
    settlement_file_id: int,
    *,
    run_date: date | None = None,
    resolved: list[PaymentOutcome] | None = None,
) -> ReconciliationReport:
    """Write the file's report and differences, and resolve its Unknown payments.

    run_date defaults to today in Cairo. When a `resolved` list is given, a
    frozen PaymentOutcome of every payment this run completed or failed is
    appended to it, in order, so the caller can notify after its commit.

    Returns the report (flushed, not committed); a file that already has a
    report gets that report back and nothing is written (nothing is listed in
    `resolved` either). Raises SettlementFileNotFound, and the errors of
    complete_payment / fail_payment other than InvalidTransition.
    """
    settlement_file = _lock_file(session, settlement_file_id)
    existing = session.scalars(
        select(ReconciliationReport)
        .where(ReconciliationReport.settlement_file_id == settlement_file.id)
    ).first()
    if existing is not None:
        return existing

    report = ReconciliationReport(
        settlement_file_id=settlement_file.id,
        run_date=run_date or today_in_cairo(),
        generated_at=datetime.now(UTC),
    )
    session.add(report)
    session.flush()  # the differences need report.id
    run = _Run(session, settlement_file, report, resolved)

    lines = session.scalars(
        select(SettlementLine)
        .where(SettlementLine.settlement_file_id == settlement_file.id)
        .order_by(SettlementLine.id)
    ).all()
    service_ids = set(service_ids_for_biller(session, settlement_file.biller_id))
    known = get_payments_by_references(
        session, [line.payment_reference for line in lines]
    )
    for line in lines:
        payment = known.get(line.payment_reference)
        if payment is None or payment.biller_service_id not in service_ids:
            run.flag(
                MISSING_IN_PAYLINK, line.payment_reference, settlement_status=line.status
            )
        else:
            run.check_line(line, payment)

    listed = {line.payment_reference for line in lines}
    start, end = _cairo_day(settlement_file.business_date)
    expected = list_payments_for_services(
        session, service_ids, created_from=start, created_before=end,
        states=EXPECTED_IN_FILE,
    )
    for payment in expected:
        if payment.reference in listed:
            continue
        run.flag(MISSING_IN_SETTLEMENT, payment.reference, payment=payment)
        if payment.state == UNKNOWN and payment.requery_count >= MAX_REQUERIES:
            run.fail_unlisted_unknown(payment)

    session.flush()
    return report
