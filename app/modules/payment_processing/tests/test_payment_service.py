"""create_payment and transition against real PostgreSQL (one connection).

The session fixture has autoflush=False like the app, so every check below
reads what the service really sent to the database, not what autoflush
would have sent for it.
"""

import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

import app.modules.payment_processing as payment_processing
from app.modules.payment_processing import (
    Payment,
    PaymentStateChange,
    create_payment,
    transition,
)
from app.modules.payment_processing.exceptions import (
    InvalidPaymentAmount,
    PaymentNotFound,
)
from app.modules.payment_processing.state import InvalidTransition

ALL_STATES = [
    "Initiated", "FundsHeld", "SentToBiller", "Completed",
    "Failed", "Unknown", "Rejected", "Refunded",
]
ALLOWED = {
    "Initiated": ["FundsHeld", "Rejected"],
    "FundsHeld": ["SentToBiller"],
    "SentToBiller": ["Completed", "Failed", "Unknown"],
    "Unknown": ["Completed", "Failed"],
    "Failed": ["Refunded"],
}
ALLOWED_PAIRS = [(src, dst) for src, targets in ALLOWED.items() for dst in targets]
FORBIDDEN_PAIRS = [
    (src, dst)
    for src in ALL_STATES
    for dst in ALL_STATES
    if (src, dst) not in ALLOWED_PAIRS
]

REFERENCE_FORMAT = re.compile(r"^PL-[0-9A-F]{12}$")
LIMIT = Decimal("9999999999.99")  # the largest value NUMERIC(12,2) can store


def make(session, customer, biller_service, *, key="key-1", **overrides):
    """Call create_payment with sensible defaults; overrides replace them."""
    arguments = {
        "customer_id": customer.id,
        "idempotency_key": key,
        "biller_service_id": biller_service.id,
        "bill_amount": Decimal("100.00"),
        "fee": Decimal("2.50"),
        "customer_inputs": {"account_number": "12345"},
    }
    arguments.update(overrides)
    return create_payment(session, **arguments)


def history(session, payment_id):
    """The payment's state changes, oldest first, read straight from the database."""
    return session.scalars(
        select(PaymentStateChange)
        .where(PaymentStateChange.payment_id == payment_id)
        .order_by(PaymentStateChange.id)
    ).all()


def assert_aware_and_recent(moment):
    """A timezone-aware time within one minute of now, whatever time zone
    the PostgreSQL server returns it in (CI runs in UTC, a local server may
    run in Cairo time). Subtracting aware times compares the real instant."""
    assert moment.tzinfo is not None
    assert abs(datetime.now(UTC) - moment) < timedelta(minutes=1)


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def payment_in_state(session, customer, biller_service, state):
    """A payment (with its creation history row) forced into `state`.

    The state is written directly so each transition test starts exactly where
    it needs to, without depending on other transitions.
    """
    payment, _ = make(session, customer, biller_service)
    session.execute(
        update(Payment).where(Payment.id == payment.id).values(state=state)
    )
    session.expire_all()
    return payment.id


# ---- create_payment ---------------------------------------------------------------
def test_first_request_creates_an_initiated_payment(session, customer, biller_service):
    payment, created = make(session, customer, biller_service)

    assert created is True
    assert payment.id is not None
    assert payment.state == "Initiated"
    assert payment.customer_id == customer.id
    assert payment.biller_service_id == biller_service.id
    assert payment.agent_id is None
    assert payment.idempotency_key == "key-1"
    assert payment.customer_inputs == {"account_number": "12345"}
    assert payment.bill_amount == Decimal("100.00")
    assert isinstance(payment.bill_amount, Decimal)
    assert payment.fee == Decimal("2.50")
    assert isinstance(payment.fee, Decimal)


def test_the_payment_is_really_written_to_the_database(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)

    session.expire_all()
    stored = session.get(Payment, payment.id)

    assert stored.state == "Initiated"
    assert stored.bill_amount == Decimal("100.00")
    assert stored.fee == Decimal("2.50")


def test_an_agent_id_is_stored(session, customer, biller_service, agent):
    payment, _ = make(session, customer, biller_service, agent_id=agent.id)

    assert payment.agent_id == agent.id


def test_created_at_is_timezone_aware_utc(session, customer, biller_service):
    before = datetime.now(UTC)

    payment, _ = make(session, customer, biller_service)

    after = datetime.now(UTC)
    assert payment.created_at.tzinfo is not None
    assert payment.created_at.utcoffset() == timedelta(0)
    assert before <= payment.created_at <= after


def test_created_at_survives_a_round_trip_as_the_same_instant(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)
    written = payment.created_at

    session.expire_all()
    stored = session.get(Payment, payment.id)

    assert stored.created_at.tzinfo is not None
    assert stored.created_at == written


def test_the_first_history_row_is_written_on_creation(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)

    rows = history(session, payment.id)

    assert len(rows) == 1
    assert rows[0].from_state is None
    assert rows[0].to_state == "Initiated"
    assert_aware_and_recent(rows[0].changed_at)
    assert isinstance(rows[0].trigger_source, str)
    assert 0 < len(rows[0].trigger_source) <= 60  # NOT NULL, VARCHAR(60)


def test_same_key_twice_returns_the_same_payment_and_created_false(
    session, customer, biller_service
):
    first, first_created = make(session, customer, biller_service)

    second, second_created = make(session, customer, biller_service)

    assert first_created is True
    assert second_created is False
    assert second.id == first.id
    assert second.reference == first.reference
    assert count(session, Payment) == 1
    assert len(history(session, first.id)) == 1  # no second "created" history row


def test_same_key_with_a_different_payload_still_returns_the_first_payment(
    session, customer, biller_service
):
    first, _ = make(session, customer, biller_service)

    second, created = make(
        session, customer, biller_service, bill_amount=Decimal("999.00")
    )

    assert created is False
    assert second.id == first.id
    assert second.bill_amount == Decimal("100.00")  # the first request wins
    assert count(session, Payment) == 1


def test_first_history_row_names_the_customer_as_the_trigger(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)

    assert history(session, payment.id)[0].trigger_source == f"customer:{customer.id}"


def test_first_history_row_names_the_agent_as_the_trigger_when_there_is_one(
    session, customer, biller_service, agent
):
    payment, _ = make(session, customer, biller_service, agent_id=agent.id)

    assert history(session, payment.id)[0].trigger_source == f"agent:{agent.id}"


@pytest.mark.parametrize("bad", [100.0, 100, "100.00", None, True, Decimal("NaN")])
def test_a_bill_amount_that_is_not_a_finite_decimal_is_refused(
    session, customer, biller_service, bad
):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, bill_amount=bad)

    assert count(session, Payment) == 0  # nothing was written
    assert count(session, PaymentStateChange) == 0


@pytest.mark.parametrize("bad", [2.5, 2, "2.50", None, Decimal("Infinity")])
def test_a_fee_that_is_not_a_finite_decimal_is_refused(
    session, customer, biller_service, bad
):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, fee=bad)

    assert count(session, Payment) == 0


# ---- amount rules: at most 2 decimals, bill above zero, fee not negative ----------
# Without these checks NUMERIC(12,2) would silently round 100.005 to 100.01.
@pytest.mark.parametrize(
    "bad", [Decimal("100.005"), Decimal("0.001"), Decimal("1.2345")]
)
def test_a_bill_amount_with_more_than_two_decimal_places_is_refused(
    session, customer, biller_service, bad
):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, bill_amount=bad)

    assert count(session, Payment) == 0
    assert count(session, PaymentStateChange) == 0


@pytest.mark.parametrize("bad", [Decimal("0"), Decimal("0.00"), Decimal("-1.00")])
def test_a_bill_amount_of_zero_or_less_is_refused(
    session, customer, biller_service, bad
):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, bill_amount=bad)

    assert count(session, Payment) == 0
    assert count(session, PaymentStateChange) == 0


@pytest.mark.parametrize("bad", [Decimal("2.505"), Decimal("0.001")])
def test_a_fee_with_more_than_two_decimal_places_is_refused(
    session, customer, biller_service, bad
):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, fee=bad)

    assert count(session, Payment) == 0


@pytest.mark.parametrize("bad", [Decimal("-0.01"), Decimal("-5.00")])
def test_a_negative_fee_is_refused(session, customer, biller_service, bad):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, fee=bad)

    assert count(session, Payment) == 0


@pytest.mark.parametrize("fee", [Decimal("0"), Decimal("0.00")])
def test_a_zero_fee_is_allowed(session, customer, biller_service, fee):
    payment, created = make(session, customer, biller_service, fee=fee)

    assert created is True
    assert payment.fee == Decimal("0.00")


@pytest.mark.parametrize(
    "amount", [Decimal("0.01"), Decimal("100"), Decimal("100.5"), Decimal("100.500")]
)
def test_amounts_with_at_most_two_decimal_places_are_stored_exactly(
    session, customer, biller_service, amount
):
    payment, _ = make(session, customer, biller_service, bill_amount=amount)

    session.expire_all()
    assert session.get(Payment, payment.id).bill_amount == amount


# ---- upper limit: what the NUMERIC(12,2) columns can hold -----------------------
# Without it a huge amount reaches the database and fails with a raw DataError.
@pytest.mark.parametrize(
    "bad", [Decimal("10000000000.00"), Decimal("99999999999.99"), Decimal("1E+30")]
)
def test_a_bill_amount_above_the_limit_is_refused(
    session, customer, biller_service, bad
):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, bill_amount=bad)

    assert count(session, Payment) == 0
    assert count(session, PaymentStateChange) == 0


@pytest.mark.parametrize(
    "bad", [Decimal("10000000000.00"), Decimal("99999999999.99"), Decimal("1E+30")]
)
def test_a_fee_above_the_limit_is_refused(session, customer, biller_service, bad):
    with pytest.raises(InvalidPaymentAmount):
        make(session, customer, biller_service, fee=bad)

    assert count(session, Payment) == 0


def test_the_limit_itself_is_accepted_for_the_bill_amount_and_the_fee(
    session, customer, biller_service
):
    payment, created = make(
        session, customer, biller_service, bill_amount=LIMIT, fee=LIMIT
    )

    session.expire_all()
    stored = session.get(Payment, payment.id)
    assert created is True
    assert stored.bill_amount == LIMIT
    assert stored.fee == LIMIT


def test_the_same_key_for_another_customer_creates_another_payment(
    session, customer, other_customer, biller_service
):
    first, _ = make(session, customer, biller_service)

    second, created = make(session, other_customer, biller_service)

    assert created is True
    assert second.id != first.id
    assert count(session, Payment) == 2


def test_a_new_key_creates_another_payment(session, customer, biller_service):
    first, _ = make(session, customer, biller_service, key="key-1")

    second, created = make(session, customer, biller_service, key="key-2")

    assert created is True
    assert second.id != first.id


# ---- reference ----------------------------------------------------------------------
def test_reference_is_PL_plus_12_uppercase_hex_characters(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)

    assert payment.reference.startswith("PL-")
    assert REFERENCE_FORMAT.match(payment.reference)


def test_references_are_unique_across_many_payments(session, customer, biller_service):
    references = [
        make(session, customer, biller_service, key=f"key-{n}")[0].reference
        for n in range(50)
    ]

    assert all(REFERENCE_FORMAT.match(reference) for reference in references)
    assert len(set(references)) == 50


# ---- public interface ---------------------------------------------------------------
def test_the_public_functions_are_exported_from_the_package():
    from app.modules.payment_processing import payment_service

    assert payment_processing.create_payment is payment_service.create_payment
    assert payment_processing.transition is payment_service.transition
    assert "create_payment" in payment_processing.__all__
    assert "transition" in payment_processing.__all__


# ---- transition: allowed moves ---------------------------------------------------------
@pytest.mark.parametrize("src, dst", ALLOWED_PAIRS)
def test_every_allowed_transition_writes_exactly_one_history_row(
    session, customer, biller_service, src, dst
):
    payment_id = payment_in_state(session, customer, biller_service, src)

    result = transition(
        session, payment_id, dst, trigger_source="system:test", reason="a reason"
    )

    assert result.id == payment_id
    assert result.state == dst
    session.expire_all()
    assert session.get(Payment, payment_id).state == dst  # it reached the database
    rows = history(session, payment_id)
    assert len(rows) == 2  # the creation row plus this one move
    move = rows[-1]
    assert (move.from_state, move.to_state) == (src, dst)
    assert move.trigger_source == "system:test"
    assert move.reason == "a reason"
    assert_aware_and_recent(move.changed_at)


def test_reason_is_optional_and_stored_as_null(session, customer, biller_service):
    payment, _ = make(session, customer, biller_service)

    transition(session, payment.id, "FundsHeld", trigger_source="system:test")

    assert history(session, payment.id)[-1].reason is None


def test_reason_goes_to_the_history_and_not_to_status_reason(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)

    transition(
        session, payment.id, "Rejected", trigger_source="system:test", reason="why"
    )

    session.expire_all()
    assert history(session, payment.id)[-1].reason == "why"
    assert session.get(Payment, payment.id).status_reason is None


def test_transition_on_an_unknown_payment_raises_payment_not_found(session):
    with pytest.raises(PaymentNotFound):
        transition(session, 987654321, "FundsHeld", trigger_source="system:test")

    assert count(session, PaymentStateChange) == 0


def test_a_full_life_cycle_keeps_the_history_in_order(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)
    for target in ("FundsHeld", "SentToBiller", "Unknown", "Completed"):
        transition(session, payment.id, target, trigger_source="system:test")

    rows = history(session, payment.id)

    assert [(row.from_state, row.to_state) for row in rows] == [
        (None, "Initiated"),
        ("Initiated", "FundsHeld"),
        ("FundsHeld", "SentToBiller"),
        ("SentToBiller", "Unknown"),
        ("Unknown", "Completed"),
    ]
    times = [row.changed_at for row in rows]
    assert times == sorted(times)
    session.expire_all()
    assert session.get(Payment, payment.id).state == "Completed"


# ---- transition: refused moves ---------------------------------------------------------
@pytest.mark.parametrize("src, dst", FORBIDDEN_PAIRS)
def test_every_forbidden_transition_raises_and_writes_nothing(
    session, customer, biller_service, src, dst
):
    payment_id = payment_in_state(session, customer, biller_service, src)

    with pytest.raises(InvalidTransition):
        transition(session, payment_id, dst, trigger_source="system:test")

    session.expire_all()
    assert session.get(Payment, payment_id).state == src  # unchanged
    assert len(history(session, payment_id)) == 1  # only the creation row


def test_an_unknown_target_state_raises_invalid_transition_and_writes_nothing(
    session, customer, biller_service
):
    payment, _ = make(session, customer, biller_service)

    with pytest.raises(InvalidTransition):
        transition(session, payment.id, "Bogus", trigger_source="system:test")

    session.expire_all()
    assert session.get(Payment, payment.id).state == "Initiated"
    assert len(history(session, payment.id)) == 1
