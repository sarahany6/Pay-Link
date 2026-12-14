"""PaymentRepository: lookups and the idempotency unique rule.

The row lock (get_for_update) needs two real connections, so it is tested in
test_payment_concurrency.py.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.payment_processing import Payment
from app.modules.payment_processing.idempotency import DuplicateKey
from app.modules.payment_processing.repository import PaymentRepository


def build_payment(customer_id, biller_service_id, *, key="key-1", reference="PL-AAAAAAAAAAAA"):
    return Payment(
        reference=reference,
        idempotency_key=key,
        customer_id=customer_id,
        biller_service_id=biller_service_id,
        bill_amount=Decimal("100.00"),
        fee=Decimal("2.50"),
        state="Initiated",
        created_at=datetime.now(UTC),
    )


@pytest.fixture
def repo(session):
    return PaymentRepository(session)


# ---- get_by_key ---------------------------------------------------------------
def test_get_by_key_returns_none_when_nothing_is_stored(repo, customer):
    assert repo.get_by_key(customer.id, "missing") is None


def test_get_by_key_returns_the_stored_payment(repo, customer, biller_service):
    payment = build_payment(customer.id, biller_service.id)
    repo.add(customer.id, "key-1", payment)

    assert repo.get_by_key(customer.id, "key-1") is payment


def test_get_by_key_is_scoped_to_the_customer(
    repo, customer, other_customer, biller_service
):
    repo.add(customer.id, "key-1", build_payment(customer.id, biller_service.id))

    assert repo.get_by_key(other_customer.id, "key-1") is None


# ---- add ----------------------------------------------------------------------
def test_add_stores_the_payment_and_returns_it(repo, customer, biller_service):
    payment = build_payment(customer.id, biller_service.id)

    returned = repo.add(customer.id, "key-1", payment)

    assert returned is payment
    assert payment.id is not None  # it was flushed, so the database gave it an id


def test_the_same_key_for_another_customer_is_allowed(
    repo, customer, other_customer, biller_service
):
    repo.add(customer.id, "key-1", build_payment(customer.id, biller_service.id))

    second = build_payment(
        other_customer.id, biller_service.id, reference="PL-BBBBBBBBBBBB"
    )
    repo.add(other_customer.id, "key-1", second)

    assert second.id is not None


def test_add_raises_duplicate_key_for_the_same_customer_and_key(
    repo, customer, biller_service
):
    repo.add(customer.id, "key-1", build_payment(customer.id, biller_service.id))
    clash = build_payment(customer.id, biller_service.id, reference="PL-BBBBBBBBBBBB")

    with pytest.raises(DuplicateKey):
        repo.add(customer.id, "key-1", clash)


def test_the_session_is_still_usable_after_a_duplicate_key(
    repo, customer, biller_service
):
    first = build_payment(customer.id, biller_service.id)
    repo.add(customer.id, "key-1", first)
    clash = build_payment(customer.id, biller_service.id, reference="PL-BBBBBBBBBBBB")
    with pytest.raises(DuplicateKey):
        repo.add(customer.id, "key-1", clash)

    # The savepoint was rolled back, not the whole transaction:
    assert repo.get_by_key(customer.id, "key-1") is first  # earlier work survived
    another = build_payment(
        customer.id, biller_service.id, key="key-2", reference="PL-CCCCCCCCCCCC"
    )
    repo.add(customer.id, "key-2", another)  # and new work still goes through
    assert another.id is not None


def test_add_only_turns_the_idempotency_constraint_into_duplicate_key(
    repo, customer, biller_service
):
    repo.add(customer.id, "key-1", build_payment(customer.id, biller_service.id))
    # different key, same reference: a different unique constraint is violated
    same_reference = build_payment(customer.id, biller_service.id, key="key-2")

    with pytest.raises(IntegrityError):
        repo.add(customer.id, "key-2", same_reference)

    # and the session is still usable here too
    assert repo.get_by_key(customer.id, "key-1") is not None


# ---- get_by_reference ---------------------------------------------------------
def test_get_by_reference_returns_the_payment(repo, customer, biller_service):
    payment = build_payment(customer.id, biller_service.id)
    repo.add(customer.id, "key-1", payment)

    assert repo.get_by_reference("PL-AAAAAAAAAAAA") is payment


def test_get_by_reference_returns_none_for_an_unknown_reference(repo):
    assert repo.get_by_reference("PL-000000000000") is None


# ---- get_for_update (without a second connection) -------------------------------
def test_get_for_update_returns_the_payment(repo, customer, biller_service):
    payment = build_payment(customer.id, biller_service.id)
    repo.add(customer.id, "key-1", payment)

    assert repo.get_for_update(payment.id) is payment


def test_get_for_update_returns_none_for_an_unknown_id(repo):
    assert repo.get_for_update(987654321) is None
