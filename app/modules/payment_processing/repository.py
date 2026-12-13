"""PaymentRepository: the only place that talks to the payments table.

The session is passed in and is never committed here: the caller owns the
transaction (same rule as the wallet service). The repository only flushes.
"""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.payment_processing.idempotency import DuplicateKey
from app.modules.payment_processing.models import Payment

IDEMPOTENCY_CONSTRAINT = "uq_payments_customer_id_idempotency_key"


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
