"""Support account management service: block, unblock, rules, no commit."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.orm import sessionmaker

from app.modules.accounts_wallet.models import AuditRecord, User
from app.modules.accounts_wallet.services import account_status_service
from app.modules.support.services import account_management_service
from app.modules.support.services.account_management_service import (
    block_account,
    unblock_account,
)
from app.modules.support.services.exceptions import (
    AccountAlreadyBlocked,
    AccountNotBlocked,
    InvalidBlockData,
    InvalidSupportEmployee,
    InvalidTargetRole,
    SupportModuleError,
    TargetUserNotFound,
)

PAST = datetime(2000, 1, 1, tzinfo=UTC)
NAIVE_FUTURE = datetime(2999, 1, 1)  # no timezone


@pytest.fixture(autouse=True)
def isolate_account_status_session_factory(engine, monkeypatch):
    """Keep the independent expiry session bound to the isolated test DB."""
    factory = sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(account_status_service, "SessionLocal", factory)


def do_block(session, actor, target_user_id, block_until, **overrides):
    kwargs = {"reason": "Suspicious activity", "blocked_until": block_until}
    kwargs.update(overrides)
    return block_account(
        session, actor=actor, target_user_id=target_user_id, **kwargs
    )


def do_unblock(session, actor, target_user_id):
    return unblock_account(session, actor=actor, target_user_id=target_user_id)


def state(user):
    return user.status, user.blocked_until, user.block_reason


def db_row(session, user_id):
    """Read the row straight from the database, bypassing the ORM objects."""
    return (
        session.connection()
        .execute(
            text(
                "SELECT status, blocked_until, block_reason "
                "FROM users WHERE id = :id"
            ),
            {"id": user_id},
        )
        .one()
    )


# ---------------------------------------------------------------- block: success
@pytest.mark.parametrize("target_fixture", ["customer", "agent"])
def test_block_sets_status_until_and_reason(
    session, support, block_until, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)

    result = do_block(session, support, target.id, block_until)

    assert result is target
    assert state(result) == ("Blocked", block_until, "Suspicious activity")


def test_block_flushes_to_the_database(session, support, customer, block_until):
    do_block(session, support, customer.id, block_until)

    row = db_row(session, customer.id)
    assert row.status == "Blocked"
    assert row.blocked_until == block_until
    assert row.block_reason == "Suspicious activity"


def test_block_strips_the_reason(session, support, customer, block_until):
    do_block(session, support, customer.id, block_until, reason="  Fraud  ")

    assert customer.block_reason == "Fraud"


def test_block_accepts_a_255_character_reason(
    session, support, customer, block_until
):
    padded = "  " + "x" * 255 + "  "

    do_block(session, support, customer.id, block_until, reason=padded)

    assert customer.block_reason == "x" * 255


def test_block_only_changes_the_target(
    session, support, customer, agent, block_until
):
    do_block(session, support, customer.id, block_until)

    assert state(agent) == ("Active", None, None)
    assert state(support) == ("Active", None, None)


def test_block_can_be_added_while_velocity_block_is_active(
    session, support, customer, block_until
):
    velocity_until = block_until + timedelta(days=1)
    customer.status = "Blocked"
    customer.velocity_blocked_until = velocity_until
    customer.velocity_block_reason = "Velocity threshold"
    session.flush()

    do_block(session, support, customer.id, block_until)
    session.flush()

    assert state(customer) == ("Blocked", block_until, "Suspicious activity")
    assert customer.velocity_blocked_until == velocity_until
    assert customer.velocity_block_reason == "Velocity threshold"


# ------------------------------------------------------------- unblock: success
@pytest.mark.parametrize("target_fixture", ["blocked_customer", "blocked_agent"])
def test_unblock_clears_status_and_block_fields(
    session, support, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)

    result = do_unblock(session, support, target.id)

    assert result is target
    assert state(result) == ("Active", None, None)


def test_unblock_flushes_to_the_database(session, support, blocked_customer):
    do_unblock(session, support, blocked_customer.id)

    row = db_row(session, blocked_customer.id)
    assert (row.status, row.blocked_until, row.block_reason) == ("Active", None, None)


def test_unblock_preserves_active_velocity_block(
    session, support, customer, block_until
):
    velocity_until = block_until + timedelta(days=1)
    customer.status = "Blocked"
    customer.blocked_until = block_until
    customer.block_reason = "Support review"
    customer.velocity_blocked_until = velocity_until
    customer.velocity_block_reason = "Velocity threshold"
    session.flush()

    do_unblock(session, support, customer.id)
    session.flush()

    assert state(customer) == ("Blocked", None, None)
    assert customer.velocity_blocked_until == velocity_until
    assert customer.velocity_block_reason == "Velocity threshold"


def test_unblock_expires_velocity_source_before_clearing_support(
    session, support, customer, block_until, monkeypatch
):
    customer.status = "Blocked"
    customer.blocked_until = block_until
    customer.block_reason = "Support review"
    customer.velocity_blocked_until = PAST
    customer.velocity_block_reason = "Expired velocity threshold"
    session.flush()

    def expire_velocity_source(user_id, *, now=None):
        assert user_id == customer.id
        assert now is None
        customer.velocity_blocked_until = None
        customer.velocity_block_reason = None
        return True

    monkeypatch.setattr(
        account_management_service, "expire_user_blocks", expire_velocity_source
    )

    do_unblock(session, support, customer.id)
    session.flush()

    assert state(customer) == ("Active", None, None)
    assert customer.velocity_blocked_until is None
    assert customer.velocity_block_reason is None


def test_unblock_legacy_blocked_user_does_not_activate_it(
    session, support, make_user
):
    legacy = make_user("Customer", status="Blocked")

    with pytest.raises(AccountNotBlocked):
        do_unblock(session, support, legacy.id)

    assert legacy.status == "Blocked"
    assert legacy.blocked_until is None
    assert legacy.block_reason is None
    assert legacy.velocity_blocked_until is None
    assert legacy.velocity_block_reason is None


def test_block_legacy_blocked_user_is_still_rejected(
    session, support, make_user, block_until
):
    legacy = make_user("Customer", status="Blocked")

    with pytest.raises(AccountAlreadyBlocked):
        do_block(session, support, legacy.id, block_until)

    assert legacy.status == "Blocked"
    assert legacy.blocked_until is None
    assert legacy.block_reason is None


def test_block_unblock_block_again(session, support, agent, block_until):
    do_block(session, support, agent.id, block_until)
    do_unblock(session, support, agent.id)

    do_block(session, support, agent.id, block_until, reason="Second block")

    assert state(agent) == ("Blocked", block_until, "Second block")


# --------------------------------------------------------- state rules (7 and 8)
def test_block_twice_fails_and_keeps_the_first_block(
    session, support, customer, block_until
):
    do_block(session, support, customer.id, block_until, reason="First")

    with pytest.raises(AccountAlreadyBlocked):
        do_block(
            session,
            support,
            customer.id,
            block_until + timedelta(days=1),
            reason="Second",
        )

    assert state(customer) == ("Blocked", block_until, "First")


def test_block_an_already_blocked_fixture_user_fails(
    session, support, blocked_agent, block_until
):
    with pytest.raises(AccountAlreadyBlocked):
        do_block(session, support, blocked_agent.id, block_until)


@pytest.mark.parametrize("target_fixture", ["customer", "agent"])
def test_unblock_an_active_account_fails(
    session, support, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)

    with pytest.raises(AccountNotBlocked):
        do_unblock(session, support, target.id)

    assert state(target) == ("Active", None, None)


def test_unblock_twice_fails(session, support, blocked_customer):
    do_unblock(session, support, blocked_customer.id)

    with pytest.raises(AccountNotBlocked):
        do_unblock(session, support, blocked_customer.id)


# ------------------------------------------------------- target role rules (1, 2)
@pytest.mark.parametrize("target_fixture", ["admin", "other_support"])
def test_admin_and_support_employee_cannot_be_blocked(
    session, support, block_until, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)

    with pytest.raises(InvalidTargetRole):
        do_block(session, support, target.id, block_until)

    assert state(target) == ("Active", None, None)


@pytest.mark.parametrize("target_fixture", ["admin", "other_support"])
def test_admin_and_support_employee_cannot_be_unblocked(
    session, support, request, target_fixture
):
    target = request.getfixturevalue(target_fixture)

    with pytest.raises(InvalidTargetRole):
        do_unblock(session, support, target.id)


def test_support_employee_cannot_block_themselves(session, support, block_until):
    with pytest.raises(InvalidTargetRole):
        do_block(session, support, support.id, block_until)

    assert state(support) == ("Active", None, None)


# ------------------------------------------------------------- target not found
@pytest.mark.parametrize(
    "bad_id", [999_999, 0, -1, True, "1", None, 2**63]
)
def test_block_unknown_or_invalid_target_id(session, support, block_until, bad_id):
    with pytest.raises(TargetUserNotFound):
        do_block(session, support, bad_id, block_until)


@pytest.mark.parametrize(
    "bad_id", [999_999, 0, -1, True, "1", None, 2**63]
)
def test_unblock_unknown_or_invalid_target_id(session, support, bad_id):
    with pytest.raises(TargetUserNotFound):
        do_unblock(session, support, bad_id)


# --------------------------------------------------------------- actor rules (3)
@pytest.mark.parametrize(
    "actor_fixture", ["customer", "agent", "admin", "blocked_support"]
)
def test_only_an_active_support_employee_can_block(
    session, customer, block_until, request, actor_fixture
):
    actor = request.getfixturevalue(actor_fixture)
    target = customer if actor is not customer else request.getfixturevalue("agent")

    with pytest.raises(InvalidSupportEmployee):
        do_block(session, actor, target.id, block_until)

    assert state(target) == ("Active", None, None)


@pytest.mark.parametrize(
    "actor_fixture", ["customer", "agent", "admin", "blocked_support"]
)
def test_only_an_active_support_employee_can_unblock(
    session, blocked_customer, request, actor_fixture
):
    actor = request.getfixturevalue(actor_fixture)

    with pytest.raises(InvalidSupportEmployee):
        do_unblock(session, actor, blocked_customer.id)

    assert blocked_customer.status == "Blocked"


@pytest.mark.parametrize(
    "bad_actor", [None, SimpleNamespace(id=1), User(), "support", 1]
)
def test_missing_or_invalid_actor_object(session, customer, block_until, bad_actor):
    with pytest.raises(InvalidSupportEmployee):
        do_block(session, bad_actor, customer.id, block_until)

    with pytest.raises(InvalidSupportEmployee):
        do_unblock(session, bad_actor, customer.id)


def test_stale_actor_object_is_checked_against_the_database(
    session, support, customer, block_until
):
    # The in-memory object still says Active, but the row was blocked meanwhile.
    assert support.status == "Active"
    session.execute(
        update(User).where(User.id == support.id).values(status="Blocked")
    )

    with pytest.raises(InvalidSupportEmployee):
        do_block(session, support, customer.id, block_until)


def test_actor_is_checked_before_the_target(session, customer, block_until):
    with pytest.raises(InvalidSupportEmployee):
        do_block(session, customer, 999_999, block_until)

    with pytest.raises(InvalidSupportEmployee):
        do_unblock(session, customer, 999_999)


# ---------------------------------------------------- block data rules (4, 5, 6)
@pytest.mark.parametrize("reason", ["", "   ", "\n\t", "x" * 256, None, 123])
def test_invalid_reason(session, support, customer, block_until, reason):
    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, block_until, reason=reason)

    assert state(customer) == ("Active", None, None)


@pytest.mark.parametrize(
    "bad_until", [PAST, NAIVE_FUTURE, "2999-01-01T00:00:00+00:00", None, 12345]
)
def test_invalid_blocked_until(session, support, customer, bad_until):
    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, bad_until)

    assert state(customer) == ("Active", None, None)


def test_blocked_until_equal_to_now_is_rejected(session, support, customer):
    moment = datetime.now(UTC) + timedelta(hours=1)

    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, moment, now=moment)


def test_blocked_until_just_after_now_is_accepted(session, support, customer):
    moment = datetime.now(UTC) + timedelta(hours=1)

    do_block(
        session,
        support,
        customer.id,
        moment + timedelta(seconds=1),
        now=moment,
    )

    assert customer.status == "Blocked"


def test_now_argument_is_used_for_the_future_check(
    session, support, customer, block_until
):
    # block_until is a week ahead of the real clock, but not of this fake one.
    fake_now = block_until + timedelta(days=1)

    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, block_until, now=fake_now)


def test_naive_now_is_rejected(session, support, customer, block_until):
    with pytest.raises(InvalidBlockData):
        do_block(
            session, support, customer.id, block_until, now=datetime(2026, 1, 1)
        )


def test_block_data_is_checked_before_the_target(session, support, block_until):
    with pytest.raises(InvalidBlockData):
        do_block(session, support, 999_999, block_until, reason=" ")


def test_a_failed_block_changes_nothing(session, support, customer, block_until):
    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, block_until, reason=" ")

    row = db_row(session, customer.id)
    assert (row.status, row.blocked_until, row.block_reason) == ("Active", None, None)


# ------------------------------------------------------------ no commit (rule 11)
def test_block_and_unblock_never_commit(
    session, support, customer, block_until, monkeypatch
):
    def fail_commit():
        pytest.fail("the service must not commit the transaction")

    monkeypatch.setattr(session, "commit", fail_commit)

    do_block(session, support, customer.id, block_until)
    do_unblock(session, support, customer.id)


def test_failed_calls_do_not_commit_or_roll_back(
    session, support, customer, block_until, monkeypatch
):
    def fail(*_args, **_kwargs):
        pytest.fail("the service must not commit or roll back")

    monkeypatch.setattr(session, "commit", fail)
    monkeypatch.setattr(session, "rollback", fail)

    with pytest.raises(AccountNotBlocked):
        do_unblock(session, support, customer.id)
    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, block_until, reason="")


# ------------------------------------------------------------------- exceptions
@pytest.mark.parametrize(
    "error",
    [
        InvalidSupportEmployee,
        TargetUserNotFound,
        InvalidTargetRole,
        InvalidBlockData,
        AccountAlreadyBlocked,
        AccountNotBlocked,
    ],
)
def test_every_error_is_a_support_module_error(error):
    assert issubclass(error, SupportModuleError)


def test_invalid_block_data_is_also_a_value_error():
    assert issubclass(InvalidBlockData, ValueError)


# ------------------------------------------------------------------- audit records
def audit_rows(session):
    return session.scalars(select(AuditRecord).order_by(AuditRecord.id)).all()


def test_block_writes_one_audit_record(session, support, customer, block_until):
    do_block(session, support, customer.id, block_until, reason="Fraud report")

    (record,) = audit_rows(session)
    assert record.action == "BlockAccount"
    assert record.who == f"support:{support.id}"
    assert record.performed_by_user_id == support.id
    assert record.why == f"user {customer.id}: Fraud report"


def test_unblock_writes_one_audit_record(session, support, blocked_customer):
    reason = blocked_customer.block_reason

    do_unblock(session, support, blocked_customer.id)

    (record,) = audit_rows(session)
    assert record.action == "UnblockAccount"
    assert record.who == f"support:{support.id}"
    assert record.performed_by_user_id == support.id
    assert str(blocked_customer.id) in record.why
    assert reason in record.why


def test_audit_why_is_cut_to_255_characters(session, support, customer, block_until):
    do_block(session, support, customer.id, block_until, reason="x" * 255)

    (record,) = audit_rows(session)
    assert len(record.why) == 255


def test_failed_block_and_unblock_write_no_audit_record(
    session, support, customer, block_until
):
    with pytest.raises(AccountNotBlocked):
        do_unblock(session, support, customer.id)
    with pytest.raises(InvalidBlockData):
        do_block(session, support, customer.id, block_until, reason="  ")

    assert audit_rows(session) == []
