"""Database-backed tests for FraudRepository."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.modules.fraud_checks.models.fraud_rule import FraudRule
from app.modules.fraud_checks.repositories.fraud_repository import FraudRepository
from app.modules.payment_processing.models.payment import Payment
from sqlalchemy import inspect
from sqlalchemy.orm.attributes import NO_VALUE


def add_rule(session, *, is_active: bool) -> FraudRule:
    rule = FraudRule(rule_type="DailyLimit", is_active=is_active)
    session.add(rule)
    session.flush()
    return rule


def add_payment(
    session,
    customer_id: int,
    biller_service_id: int,
    sequence: int,
    *,
    state: str,
    created_at: datetime,
    bill_amount: Decimal = Decimal("100.00"),
    fee: Decimal = Decimal("2.50"),
) -> Payment:
    payment = Payment(
        reference=f"PL-{sequence:012d}",
        idempotency_key=f"fraud-test-{sequence}",
        customer_id=customer_id,
        biller_service_id=biller_service_id,
        bill_amount=bill_amount,
        fee=fee,
        state=state,
        created_at=created_at,
    )
    session.add(payment)
    session.flush()
    return payment


def test_get_customer_returns_customer_with_verification_level_loaded(
    session, customer, basic_level
):
    session.expire(customer, ["verification_level"])

    result = FraudRepository(session).get_customer(customer.id)

    assert result is customer
    assert (
        inspect(result).attrs.verification_level.loaded_value is not NO_VALUE
    )
    assert result.verification_level.id == basic_level.id


def test_get_customer_returns_none_for_missing_customer(session):
    assert FraudRepository(session).get_customer(999999) is None


def test_get_customer_returns_none_for_non_customer_user(session, agent):
    assert FraudRepository(session).get_customer(agent.id) is None


def test_get_rules_returns_active_and_inactive_rows(session):
    active_rule = add_rule(session, is_active=True)
    inactive_rule = add_rule(session, is_active=False)

    rules = FraudRepository(session).get_rules()

    assert {rule.id for rule in rules} == {active_rule.id, inactive_rule.id}


def test_get_paid_today_sums_counted_bills_in_half_open_customer_range(
    session, customer, other_customer, biller_service
):
    start = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    add_payment(
        session,
        customer.id,
        biller_service.id,
        1,
        state="Completed",
        created_at=start,
        bill_amount=Decimal("100.00"),
        fee=Decimal("80.00"),
    )
    add_payment(
        session,
        customer.id,
        biller_service.id,
        2,
        state="Completed",
        created_at=start + timedelta(hours=1),
        bill_amount=Decimal("200.00"),
        fee=Decimal("90.00"),
    )
    add_payment(
        session,
        customer.id,
        biller_service.id,
        3,
        state="Completed",
        created_at=end,
        bill_amount=Decimal("300.00"),
    )
    add_payment(
        session,
        customer.id,
        biller_service.id,
        4,
        state="Failed",
        created_at=start + timedelta(hours=2),
        bill_amount=Decimal("400.00"),
    )
    add_payment(
        session,
        other_customer.id,
        biller_service.id,
        5,
        state="Completed",
        created_at=start + timedelta(hours=3),
        bill_amount=Decimal("500.00"),
    )

    total = FraudRepository(session).get_paid_today(customer.id, start, end)

    assert total == Decimal("300.00")


def test_get_paid_today_counts_payments_still_waiting_for_the_biller(
    session, customer, biller_service
):
    start = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    for sequence, state in enumerate(
        ("FundsHeld", "SentToBiller", "Unknown", "Completed"), start=20
    ):
        add_payment(
            session,
            customer.id,
            biller_service.id,
            sequence,
            state=state,
            created_at=start + timedelta(hours=1),
            bill_amount=Decimal("100.00"),
        )

    total = FraudRepository(session).get_paid_today(customer.id, start, end)

    assert total == Decimal("400.00")


def test_get_paid_today_ignores_initiated_rejected_failed_and_refunded(
    session, customer, biller_service
):
    start = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    for sequence, state in enumerate(
        ("Initiated", "Rejected", "Failed", "Refunded"), start=30
    ):
        add_payment(
            session,
            customer.id,
            biller_service.id,
            sequence,
            state=state,
            created_at=start + timedelta(hours=1),
            bill_amount=Decimal("100.00"),
        )

    total = FraudRepository(session).get_paid_today(customer.id, start, end)

    assert total == Decimal("0.00")


def test_get_paid_today_excludes_the_payment_being_checked(
    session, customer, biller_service
):
    start = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    earlier = add_payment(
        session,
        customer.id,
        biller_service.id,
        40,
        state="SentToBiller",
        created_at=start + timedelta(hours=1),
        bill_amount=Decimal("100.00"),
    )
    current = add_payment(
        session,
        customer.id,
        biller_service.id,
        41,
        state="FundsHeld",
        created_at=start + timedelta(hours=2),
        bill_amount=Decimal("250.00"),
    )

    repository = FraudRepository(session)

    assert repository.get_paid_today(customer.id, start, end) == Decimal("350.00")
    assert repository.get_paid_today(
        customer.id, start, end, exclude_payment_id=current.id
    ) == Decimal("100.00")
    assert earlier.id != current.id


def test_get_paid_today_returns_zero_when_no_counted_payments_match(
    session, customer, biller_service
):
    start = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    add_payment(
        session,
        customer.id,
        biller_service.id,
        6,
        state="Failed",
        created_at=start + timedelta(hours=1),
    )

    total = FraudRepository(session).get_paid_today(customer.id, start, end)

    assert total == Decimal("0.00")


def test_get_recent_payment_times_filters_customer_and_since_and_orders_ascending(
    session, customer, other_customer, biller_service
):
    since = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    add_payment(
        session,
        customer.id,
        biller_service.id,
        10,
        state="Completed",
        created_at=since - timedelta(seconds=1),
    )
    at_since = add_payment(
        session,
        customer.id,
        biller_service.id,
        11,
        state="Initiated",
        created_at=since,
    )
    later_completed = add_payment(
        session,
        customer.id,
        biller_service.id,
        12,
        state="Completed",
        created_at=since + timedelta(seconds=2),
    )
    excluded = add_payment(
        session,
        customer.id,
        biller_service.id,
        13,
        state="Rejected",
        created_at=since + timedelta(seconds=3),
    )
    later_failed = add_payment(
        session,
        customer.id,
        biller_service.id,
        14,
        state="Failed",
        created_at=since + timedelta(seconds=4),
    )
    add_payment(
        session,
        other_customer.id,
        biller_service.id,
        15,
        state="Completed",
        created_at=since + timedelta(seconds=1),
    )

    timestamps = FraudRepository(session).get_recent_payment_times(
        customer.id,
        since,
        exclude_payment_id=excluded.id,
    )

    assert timestamps == [
        at_since.created_at,
        later_completed.created_at,
        later_failed.created_at,
    ]


def test_get_recent_payment_times_does_not_exclude_payment_when_id_is_none(
    session, customer, biller_service
):
    since = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    first = add_payment(
        session,
        customer.id,
        biller_service.id,
        16,
        state="Rejected",
        created_at=since,
    )
    second = add_payment(
        session,
        customer.id,
        biller_service.id,
        17,
        state="Initiated",
        created_at=since + timedelta(seconds=1),
    )

    timestamps = FraudRepository(session).get_recent_payment_times(
        customer.id, since, exclude_payment_id=None
    )

    assert timestamps == [first.created_at, second.created_at]
