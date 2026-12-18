"""FraudService orchestration tests without a database."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import app.modules.fraud_checks.services.fraud_service as fraud_service_module
import pytest
from app.modules.accounts_wallet.models.user import User
from app.modules.accounts_wallet.models.verification_level import VerificationLevel
from app.modules.fraud_checks.models.fraud_rule import FraudRule
from app.modules.fraud_checks.rules.checks import FraudDecision, PaymentContext
from app.modules.fraud_checks.services.fraud_service import (
    CustomerNotFoundError,
    CustomerVerificationLevelMissingError,
    FraudService,
)
from app.modules.payment_processing.pay_flow import PaymentCheckRequest
from sqlalchemy.orm import Session

CUSTOMER_ID = 41
PAYMENT_ID = 73
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


class FakeFraudRepository:
    def __init__(
        self,
        customer: User | None,
        *,
        rules: list[FraudRule] | None = None,
        paid_today: Decimal = Decimal("0.00"),
        recent_payment_times: list[datetime] | None = None,
    ) -> None:
        self.customer = customer
        self.rules = make_required_rules() if rules is None else rules
        self.paid_today = paid_today
        self.recent_payment_times = recent_payment_times or []
        self.customer_calls: list[int] = []
        self.rules_calls = 0
        self.paid_today_calls: list[
            tuple[int, datetime, datetime, int | None]
        ] = []
        self.recent_payment_times_calls: list[
            tuple[int, datetime, int | None]
        ] = []

    def get_customer(self, customer_id: int) -> User | None:
        self.customer_calls.append(customer_id)
        return self.customer

    def get_rules(self) -> list[FraudRule]:
        self.rules_calls += 1
        return self.rules

    def get_paid_today(
        self,
        customer_id: int,
        start: datetime,
        end: datetime,
        exclude_payment_id: int | None = None,
    ) -> Decimal:
        self.paid_today_calls.append(
            (customer_id, start, end, exclude_payment_id)
        )
        return self.paid_today

    def get_recent_payment_times(
        self,
        customer_id: int,
        since: datetime,
        exclude_payment_id: int | None = None,
    ) -> list[datetime]:
        self.recent_payment_times_calls.append(
            (customer_id, since, exclude_payment_id)
        )
        return self.recent_payment_times


@pytest.fixture
def session() -> Mock:
    return Mock(spec=Session)


@pytest.fixture
def block_calls(monkeypatch) -> list[tuple]:
    """Replace apply_velocity_block so no database is needed."""
    calls: list[tuple] = []

    def fake_apply(session, user_id, until, reason):
        calls.append((session, user_id, until, reason))

    monkeypatch.setattr(fraud_service_module, "apply_velocity_block", fake_apply)
    return calls


@pytest.fixture
def patch_repository(monkeypatch):
    instances: list[object] = []

    def install(repository: FakeFraudRepository) -> list[object]:
        def create_repository(session: Session) -> FakeFraudRepository:
            instances.append(session)
            return repository

        monkeypatch.setattr(
            fraud_service_module, "FraudRepository", create_repository
        )
        return instances

    return install


def make_request(
    *,
    now: datetime = NOW,
    customer_id: int = CUSTOMER_ID,
    payment_id: int = PAYMENT_ID,
) -> PaymentCheckRequest:
    return PaymentCheckRequest(
        customer_id=customer_id,
        payment_id=payment_id,
        agent_id=None,
        biller_service_id=12,
        bill_amount=Decimal("150.00"),
        fee=Decimal("2.50"),
        total=Decimal("152.50"),
        now=now,
    )


def make_customer(
    *,
    verification_level: VerificationLevel | None = None,
    include_verification_level: bool = True,
    customer_id: int = CUSTOMER_ID,
    status: str = "Active",
    blocked_until: datetime | None = None,
) -> User:
    if verification_level is None and include_verification_level:
        verification_level = VerificationLevel(
            id=8,
            name="Verified",
            daily_limit=Decimal("30000.00"),
        )

    return User(
        id=customer_id,
        role="Customer",
        full_name="Test Customer",
        phone_number=f"01000000{customer_id:03d}",
        email=f"customer{customer_id}@example.com",
        password_hash="test-password-hash",
        status=status,
        blocked_until=blocked_until,
        block_reason="Test block" if status == "Blocked" else None,
        verification_level_id=(
            verification_level.id if verification_level is not None else 999
        ),
        verification_level=verification_level,
    )


def make_rule(
    rule_id: int,
    rule_type: str,
    *,
    is_active: bool = True,
    window_seconds: int | None = None,
) -> FraudRule:
    return FraudRule(
        id=rule_id,
        rule_type=rule_type,
        is_active=is_active,
        max_payments=5 if rule_type == "VelocityLimit" else None,
        window_seconds=window_seconds,
        block_minutes=10 if rule_type == "VelocityLimit" else None,
        min_amount=Decimal("5.00") if rule_type == "SingleAmountLimit" else None,
        max_amount=Decimal("10000.00") if rule_type == "SingleAmountLimit" else None,
    )


def make_required_rules(
    *, velocity_active: bool = True, velocity_window_seconds: int = 60
) -> list[FraudRule]:
    return [
        make_rule(1, "BlockedAccount"),
        make_rule(2, "SingleAmountLimit"),
        make_rule(3, "DailyLimit"),
        make_rule(
            4,
            "VelocityLimit",
            is_active=velocity_active,
            window_seconds=velocity_window_seconds,
        ),
    ]


def test_check_payment_raises_when_customer_is_missing(
    session, patch_repository
):
    repository = FakeFraudRepository(customer=None)
    patch_repository(repository)

    with pytest.raises(CustomerNotFoundError, match=str(CUSTOMER_ID)):
        FraudService().check_payment(session, make_request())

    assert repository.customer_calls == [CUSTOMER_ID]
    assert repository.rules_calls == 0
    assert repository.paid_today_calls == []
    assert repository.recent_payment_times_calls == []


def test_check_payment_raises_when_verification_level_is_missing(
    session, patch_repository
):
    repository = FakeFraudRepository(
        customer=make_customer(include_verification_level=False)
    )
    patch_repository(repository)

    with pytest.raises(
        CustomerVerificationLevelMissingError,
        match=str(CUSTOMER_ID),
    ):
        FraudService().check_payment(session, make_request())

    assert repository.customer_calls == [CUSTOMER_ID]
    assert repository.rules_calls == 0
    assert repository.paid_today_calls == []
    assert repository.recent_payment_times_calls == []


def test_check_payment_rejects_naive_now_before_repository_access(
    session, patch_repository
):
    repository = FakeFraudRepository(customer=make_customer())
    instances = patch_repository(repository)
    request = make_request(now=datetime(2026, 12, 15, 12, 0))

    with pytest.raises(ValueError, match="timezone-aware"):
        FraudService().check_payment(session, request)

    assert instances == []
    assert repository.customer_calls == []
    assert repository.rules_calls == 0


@pytest.mark.parametrize(
    ("now", "expected_start", "expected_end"),
    [
        (
            datetime(2026, 12, 15, 21, 59, 59, tzinfo=UTC),
            datetime(2026, 12, 14, 22, 0, tzinfo=UTC),
            datetime(2026, 12, 15, 22, 0, tzinfo=UTC),
        ),
        (
            datetime(2026, 12, 15, 22, 0, tzinfo=UTC),
            datetime(2026, 12, 15, 22, 0, tzinfo=UTC),
            datetime(2026, 12, 16, 22, 0, tzinfo=UTC),
        ),
        (
            datetime(2026, 12, 15, 22, 0, 1, tzinfo=UTC),
            datetime(2026, 12, 15, 22, 0, tzinfo=UTC),
            datetime(2026, 12, 16, 22, 0, tzinfo=UTC),
        ),
    ],
    ids=["before-midnight", "at-midnight", "after-midnight"],
)
def test_paid_today_uses_cairo_day_bounds_and_customer_id(
    session, patch_repository, now, expected_start, expected_end
):
    repository = FakeFraudRepository(
        customer=make_customer(customer_id=86),
        rules=make_required_rules(velocity_active=False),
    )
    patch_repository(repository)
    request = make_request(now=now, customer_id=86)

    FraudService().check_payment(session, request)

    assert repository.paid_today_calls == [
        (request.customer_id, expected_start, expected_end, request.payment_id)
    ]
    assert repository.recent_payment_times_calls == []


def test_velocity_query_is_skipped_when_no_active_velocity_rule_exists(
    session, patch_repository
):
    repository = FakeFraudRepository(
        customer=make_customer(),
        rules=make_required_rules(velocity_active=False),
    )
    patch_repository(repository)

    FraudService().check_payment(session, make_request())

    assert repository.recent_payment_times_calls == []


def test_inactive_velocity_rule_is_ignored(session, monkeypatch, patch_repository):
    rules = make_required_rules(velocity_active=False)
    repository = FakeFraudRepository(
        customer=make_customer(),
        rules=rules,
    )
    patch_repository(repository)
    received_rules: list[list[FraudRule]] = []

    def run_checks(rules, context):
        received_rules.append(rules)
        return FraudDecision(rejected=False)

    monkeypatch.setattr(fraud_service_module, "run_fraud_checks", run_checks)

    FraudService().check_payment(session, make_request())

    assert received_rules == [rules]
    assert repository.recent_payment_times_calls == []


def test_velocity_query_uses_widest_active_window(session, patch_repository):
    repository = FakeFraudRepository(
        customer=make_customer(),
        rules=[
            *make_required_rules()[:3],
            make_rule(1, "VelocityLimit", window_seconds=30),
            make_rule(2, "VelocityLimit", window_seconds=120),
            make_rule(3, "VelocityLimit", window_seconds=60),
        ],
    )
    patch_repository(repository)
    request = make_request()

    FraudService().check_payment(session, request)

    assert repository.recent_payment_times_calls == [
        (request.customer_id, NOW - timedelta(seconds=120), request.payment_id)
    ]


def test_velocity_query_excludes_current_payment(session, patch_repository):
    repository = FakeFraudRepository(
        customer=make_customer(),
        rules=make_required_rules(),
    )
    patch_repository(repository)
    request = make_request(payment_id=912)

    FraudService().check_payment(session, request)

    assert repository.recent_payment_times_calls == [
        (request.customer_id, NOW - timedelta(seconds=60), request.payment_id)
    ]


def test_repository_results_are_passed_into_payment_context(
    session, monkeypatch, patch_repository
):
    verification_level = VerificationLevel(
        id=8,
        name="Verified",
        daily_limit=Decimal("30000.00"),
    )
    blocked_until = NOW + timedelta(minutes=5)
    customer = make_customer(
        verification_level=verification_level,
        status="Blocked",
        blocked_until=blocked_until,
    )
    rules = make_required_rules(velocity_window_seconds=90)
    paid_today = Decimal("1250.75")
    recent_payment_times = [
        NOW - timedelta(seconds=10),
        NOW - timedelta(seconds=45),
    ]
    repository = FakeFraudRepository(
        customer=customer,
        rules=rules,
        paid_today=paid_today,
        recent_payment_times=recent_payment_times,
    )
    patch_repository(repository)
    observed: dict[str, object] = {}

    def run_checks(active_rules, context):
        observed["rules"] = active_rules
        observed["context"] = context
        return FraudDecision(rejected=False)

    monkeypatch.setattr(fraud_service_module, "run_fraud_checks", run_checks)
    request = make_request()

    FraudService().check_payment(session, request)

    assert observed["rules"] == rules
    assert observed["context"] == PaymentContext(
        amount=request.bill_amount,
        daily_limit=verification_level.daily_limit,
        paid_today=paid_today,
        recent_payment_times=recent_payment_times,
        now=request.now,
        account_status=customer.status,
        blocked_until=customer.blocked_until,
    )


def test_check_payment_returns_fraud_decision_unchanged(
    session, monkeypatch, patch_repository
):
    repository = FakeFraudRepository(
        customer=make_customer(),
        rules=make_required_rules(),
    )
    patch_repository(repository)
    expected = FraudDecision(
        rejected=True,
        reason="daily limit exceeded",
        rule_type="DailyLimit",
        rule_id=1,
    )
    monkeypatch.setattr(
        fraud_service_module,
        "run_fraud_checks",
        lambda rules, context: expected,
    )

    result = FraudService().check_payment(session, make_request())

    assert result is expected


def test_paid_today_excludes_current_payment(session, patch_repository):
    repository = FakeFraudRepository(customer=make_customer())
    patch_repository(repository)
    request = make_request(payment_id=555)

    FraudService().check_payment(session, request)

    assert repository.paid_today_calls[0][3] == 555


def test_velocity_rejection_saves_block_in_same_session(
    session, monkeypatch, patch_repository, block_calls
):
    repository = FakeFraudRepository(
        customer=make_customer(), rules=make_required_rules()
    )
    patch_repository(repository)
    block_until = NOW + timedelta(minutes=10)
    decision = FraudDecision(
        rejected=True,
        reason="too many payments: account blocked for 10 minutes",
        rule_type="VelocityLimit",
        block_until=block_until,
        rule_id=4,
    )
    monkeypatch.setattr(
        fraud_service_module, "run_fraud_checks", lambda rules, context: decision
    )

    result = FraudService().check_payment(session, make_request())

    assert result is decision
    assert block_calls == [
        (session, CUSTOMER_ID, block_until, decision.reason)
    ]
    session.commit.assert_not_called()


def test_rejection_without_block_does_not_save_a_block(
    session, monkeypatch, patch_repository, block_calls
):
    repository = FakeFraudRepository(
        customer=make_customer(), rules=make_required_rules()
    )
    patch_repository(repository)
    decision = FraudDecision(
        rejected=True,
        reason="daily limit exceeded",
        rule_type="DailyLimit",
        rule_id=3,
    )
    monkeypatch.setattr(
        fraud_service_module, "run_fraud_checks", lambda rules, context: decision
    )

    FraudService().check_payment(session, make_request())

    assert block_calls == []


def test_allowed_payment_does_not_save_a_block(
    session, patch_repository, block_calls
):
    repository = FakeFraudRepository(
        customer=make_customer(), rules=make_required_rules()
    )
    patch_repository(repository)

    result = FraudService().check_payment(session, make_request())

    assert not result.rejected
    assert block_calls == []


def test_velocity_block_end_is_passed_as_blocked_until(
    session, monkeypatch, patch_repository
):
    velocity_until = NOW + timedelta(minutes=10)
    customer = make_customer(status="Blocked")
    customer.block_reason = None
    customer.velocity_blocked_until = velocity_until
    customer.velocity_block_reason = "too many payments"
    repository = FakeFraudRepository(customer=customer)
    patch_repository(repository)
    observed: dict[str, object] = {}

    def run_checks(rules, context):
        observed["context"] = context
        return FraudDecision(rejected=False)

    monkeypatch.setattr(fraud_service_module, "run_fraud_checks", run_checks)

    FraudService().check_payment(session, make_request())

    assert observed["context"].blocked_until == velocity_until
