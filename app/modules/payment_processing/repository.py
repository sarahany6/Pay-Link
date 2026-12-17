"""PaymentRepository: the only place that talks to the payments table.

The session is passed in and is never committed here: the caller owns the
transaction (same rule as the wallet service). The repository only flushes.
"""

from collections.abc import Collection
from datetime import datetime

from sqlalchemy import Row, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.payment_processing.idempotency import DuplicateKey
from app.modules.payment_processing.models import Payment, PaymentStateChange
from app.modules.payment_processing.state.states import SentToBiller, Unknown

IDEMPOTENCY_CONSTRAINT = "uq_payments_customer_id_idempotency_key"
# The columns of a PaymentSummary (payment_queries.py), named like its fields.
SUMMARY_COLUMNS = (
    Payment.id,
    Payment.reference,
    Payment.biller_service_id,
    Payment.state,
    Payment.bill_amount,
    Payment.fee,
    Payment.created_at,
    Payment.requery_count,
)


def _violated_constraint(error: IntegrityError) -> str | None:
    """The name of the constraint PostgreSQL says was broken (psycopg diag)."""
    diag = getattr(error.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


class PaymentRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_key(self, customer_id: int, key: str) -> Payment | None:
        return self._session.scalars(
            select(Payment).where(
                Payment.customer_id == customer_id,
                Payment.idempotency_key == key,
            )
        ).first()

    def add(self, customer_id: int, key: str, payment: Payment) -> Payment:
        """Insert the payment; raise DuplicateKey if (customer, key) is taken.

        The insert runs inside a SAVEPOINT. If PostgreSQL refuses it, only the
        savepoint is rolled back, so everything the session did before is kept
        and the session can still be used (the caller then looks the winner up).
        Any other integrity error (e.g. a clashing reference) is re-raised.
        """
        try:
            with self._session.begin_nested():
                self._session.add(payment)
                self._session.flush()
        except IntegrityError as error:
            if _violated_constraint(error) == IDEMPOTENCY_CONSTRAINT:
                raise DuplicateKey(
                    f"customer {customer_id} already used idempotency key {key!r}"
                ) from error
            raise
        return payment

    def get_by_reference(self, reference: str) -> Payment | None:
        return self._session.scalars(
            select(Payment).where(Payment.reference == reference)
        ).first()

    def get_for_update(self, payment_id: int) -> Payment | None:
        """Load the payment with SELECT ... FOR UPDATE (row lock until commit).

        populate_existing makes SQLAlchemy overwrite an object that is already
        in this session with the row just read. Without it, a payment loaded
        earlier would keep its old state even though another transaction has
        changed it while we waited for the lock. Do not call this on an object
        that has unflushed changes: they would be overwritten.
        """
        return self._session.scalars(
            select(Payment)
            .where(Payment.id == payment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()

    # ---- the re-query scheduler's queries (see requery.py) ---------------------------
    def due_for_requery_ids(self, now: datetime) -> list[int]:
        """Unknown payments whose next re-query time has come, earliest first."""
        return list(
            self._session.scalars(
                select(Payment.id)
                .where(
                    Payment.state == Unknown.name,
                    Payment.next_requery_at.is_not(None),
                    Payment.next_requery_at <= now,
                )
                .order_by(Payment.next_requery_at, Payment.id)
            )
        )

    def stale_sent_to_biller_ids(self, entered_before: datetime) -> list[int]:
        """Payments still in SentToBiller that entered it before the given time,
        oldest first (the time comes from their SentToBiller history row)."""
        return list(
            self._session.scalars(
                select(Payment.id)
                .join(PaymentStateChange, PaymentStateChange.payment_id == Payment.id)
                .where(
                    Payment.state == SentToBiller.name,
                    PaymentStateChange.to_state == SentToBiller.name,
                    PaymentStateChange.changed_at < entered_before,
                )
                .order_by(PaymentStateChange.changed_at, Payment.id)
            )
        )

    def unknown_since(self, payment_id: int) -> datetime | None:
        """When the payment last became Unknown (its history row), or None."""
        return self._session.scalar(
            select(func.max(PaymentStateChange.changed_at)).where(
                PaymentStateChange.payment_id == payment_id,
                PaymentStateChange.to_state == Unknown.name,
            )
        )

    # ---- read-only rows for other modules (see payment_queries.py) -------------------
    # These select columns, not Payment objects: the values come straight from
    # the database even if an older copy of the payment is in this session, and
    # nothing a caller does with them can change a payment.
    def summary_rows_by_references(self, references: Collection[str]) -> list[Row]:
        return list(
            self._session.execute(
                select(*SUMMARY_COLUMNS).where(Payment.reference.in_(references))
            )
        )

    def summary_rows_for_services(
        self,
        biller_service_ids: Collection[int],
        *,
        created_from: datetime,
        created_before: datetime,
        states: Collection[str],
    ) -> list[Row]:
        return list(
            self._session.execute(
                select(*SUMMARY_COLUMNS)
                .where(
                    Payment.biller_service_id.in_(biller_service_ids),
                    Payment.created_at >= created_from,
                    Payment.created_at < created_before,
                    Payment.state.in_(states),
                )
                .order_by(Payment.id)
            )
        )
