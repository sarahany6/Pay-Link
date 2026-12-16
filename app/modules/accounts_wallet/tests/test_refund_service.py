"""Refunds: request, approve, reject, credit, retry after failure, no double credit."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal

import pytest
from app.modules.accounts_wallet import (
    AuditRecord,
    LedgerEntry,
    Refund,
    User,
    VerificationLevel,
    Wallet,
)
from app.modules.accounts_wallet.services import (
    approve_refund,
    credit_refund,
    get_balances,
    get_refund,
    ledger_service,
    reject_refund,
    request_refund,
)
from app.modules.accounts_wallet.services.exceptions import (
    DuplicateRefundRequest,
    InvalidAmount,
    InvalidRefund,
    RefundAlreadyDecided,
    RefundDecisionNotAllowed,
    RefundNotApproved,
    RefundNotFound,
    WalletModuleError,
    WalletNotFound,
)
from app.shared.auth.password import hash_password
from app.shared.database import Base
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

D = Decimal


@pytest.fixture
def payment(session, customer, make_payment_fn):
    payment = make_payment_fn(session, customer.id, 1)
    payment.state = "Completed"
    session.flush()
    return payment


@pytest.fixture
def payment2(session, customer, make_payment_fn):
    payment = make_payment_fn(session, customer.id, 2)
    payment.state = "Completed"
    session.flush()
    return payment


def count(session, model, **filters):
    return session.scalar(select(func.count()).select_from(model).filter_by(**filters))


@pytest.fixture
def support(session):
    user = User(
        password_hash=hash_password("TestPassword123!"),
        role="SupportEmployee",
        full_name="Support Employee",
        phone_number="01000000004",
        email="support@example.com",
    )
    session.add(user)
    session.flush()
    return user


def request(session, customer, payment, amount="100.00", **kw):
    data = {
        "payment_id": payment.id,
        "customer_id": customer.id,
        "amount": D(amount),
        "reason": "biller never delivered",
    }
    data.update(kw)
    return request_refund(session, **data)


def approve(session, refund, support, **kw):
    return approve_refund(
        session, refund_id=refund.id, decided_by_user_id=support.id, **kw
    )


def credit(session, refund):
    return credit_refund(
        session, refund_id=refund.id, who="system:refunds", why="refund approved"
    )


@pytest.fixture
def requested(session, wallet, customer, payment):
    return request(session, customer, payment)


@pytest.fixture
def approved(session, requested, support):
    return approve(session, requested, support, decision_reason="verified")


# ---- request -------------------------------------------------------------------------
def test_request_creates_a_requested_refund(session, wallet, customer, payment):
    refund = request(session, customer, payment, "100.00")
    assert refund.id is not None
    assert refund.status == "Requested"
    assert refund.payment_id == payment.id
    assert refund.customer_id == customer.id
    assert refund.amount == D("100.00")
    assert refund.reason == "biller never delivered"
    assert refund.requested_at.tzinfo is not None
    assert refund.decided_at is None
    assert refund.decided_by_user_id is None
    assert refund.credit_ledger_entry_id is None


def test_request_rejects_a_nonexistent_payment(session, wallet, customer):
    with pytest.raises(InvalidRefund, match="not found"):
        request_refund(
            session,
            payment_id=999_999_999,
            customer_id=customer.id,
            amount=D("1.00"),
            reason="biller never delivered",
        )

    assert count(session, Refund) == 0
    assert count(session, LedgerEntry) == 0


def test_request_rejects_a_payment_owned_by_another_customer(
    session, wallet, customer, other_wallet, make_payment_fn
):
    other_payment = make_payment_fn(session, other_wallet.user_id, 2)
    other_payment.state = "Completed"
    session.flush()

    with pytest.raises(InvalidRefund, match="does not belong"):
        request(
            session,
            customer,
            other_payment,
            amount="1.00",
        )

    assert count(session, Refund) == 0
    assert count(session, LedgerEntry) == 0


@pytest.mark.parametrize(
    "state",
    ["Initiated", "FundsHeld", "SentToBiller", "Failed", "Unknown", "Rejected", "Refunded"],
)
def test_request_requires_a_completed_payment(
    session, wallet, customer, payment, state
):
    payment.state = state
    session.flush()

    with pytest.raises(InvalidRefund, match="not completed"):
        request(session, customer, payment, amount="1.00")

    assert count(session, Refund) == 0
    assert count(session, LedgerEntry) == 0


def test_refund_amount_cannot_include_the_payment_fee(
    session, wallet, customer, payment
):
    assert payment.bill_amount == D("100.00")
    assert payment.fee == D("2.50")

    with pytest.raises(InvalidRefund, match="remaining refundable bill amount"):
        request(session, customer, payment, amount="100.01")

    assert count(session, Refund) == 0
    assert count(session, LedgerEntry) == 0


def test_partial_refund_is_allowed(session, wallet, customer, payment):
    refund = request(session, customer, payment, amount="37.50")

    assert refund.amount == D("37.50")
    assert refund.status == "Requested"
    assert count(session, Refund) == 1
    assert count(session, LedgerEntry) == 0


def test_request_moves_no_money(session, wallet, customer, payment):
    request(session, customer, payment)
    assert count(session, LedgerEntry) == 0
    assert get_balances(session, wallet.id).available == D("0.00")


@pytest.mark.parametrize("amount", [D("0.00"), D("-1.00"), D("1.001")])
def test_request_rejects_invalid_amounts(session, wallet, customer, payment, amount):
    with pytest.raises(InvalidAmount):
        request(session, customer, payment, amount=amount)
    assert count(session, Refund) == 0


@pytest.mark.parametrize("amount", [100.0, 100, "100.00", None])
def test_request_rejects_non_decimal_amounts(
    session, wallet, customer, payment, amount
):
    with pytest.raises(InvalidAmount, match="Decimal"):
        request_refund(
            session,
            payment_id=payment.id,
            customer_id=customer.id,
            amount=amount,
            reason="x",
        )


@pytest.mark.parametrize("reason", ["", "   ", None, "r" * 256])
def test_request_needs_a_valid_reason(session, wallet, customer, payment, reason):
    with pytest.raises(InvalidRefund):
        request(session, customer, payment, reason=reason)


def test_request_rejects_a_naive_time(session, wallet, customer, payment):
    with pytest.raises(InvalidRefund, match="timezone-aware"):
        request(
            session,
            customer,
            payment,
            requested_at=datetime(2026, 12, 1, 10, 0),
        )


def test_request_must_come_from_a_customer_with_a_wallet(
    session, wallet, agent, customer, payment, support
):
    with pytest.raises(InvalidRefund, match="not a customer"):
        request(session, support, payment)
    with pytest.raises(InvalidRefund, match="not a customer"):
        request_refund(
            session,
            payment_id=payment.id,
            customer_id=999_999_999,
            amount=D("1.00"),
            reason="x",
        )


def test_customer_without_a_wallet_is_reported(
    session, basic_level, make_payment_fn
):
    user = User(
        password_hash=hash_password("TestPassword123!"),
        role="Customer",
        full_name="No Wallet",
        phone_number="01000000008",
        email="nowallet@example.com",
        verification_level_id=basic_level.id,
    )
    session.add(user)
    session.flush()
    payment = make_payment_fn(session, user.id, 2)
    payment.state = "Completed"
    session.flush()
    with pytest.raises(WalletNotFound):
        request_refund(
            session,
            payment_id=payment.id,
            customer_id=user.id,
            amount=D("1.00"),
            reason="x",
        )


def test_a_second_active_request_for_the_payment_is_rejected(
    session, requested, customer, payment
):
    with pytest.raises(DuplicateRefundRequest):
        request(session, customer, payment)
    assert count(session, Refund) == 1


def test_an_approved_refund_also_blocks_a_new_request(
    session, approved, customer, payment
):
    with pytest.raises(DuplicateRefundRequest):
        request(session, customer, payment)


def test_a_rejected_refund_allows_a_new_request(
    session, requested, support, customer, payment
):
    reject_refund(
        session,
        refund_id=requested.id,
        decided_by_user_id=support.id,
        decision_reason="not eligible",
    )
    again = request(session, customer, payment)
    assert again.id != requested.id
    assert again.status == "Requested"


def test_rejected_refund_does_not_reduce_the_refundable_bill_amount(
    session, requested, support, customer, payment
):
    reject_refund(
        session,
        refund_id=requested.id,
        decided_by_user_id=support.id,
        decision_reason="not eligible",
    )

    replacement = request(session, customer, payment, amount="100.00")

    assert replacement.status == "Requested"
    assert count(session, Refund) == 2
    assert count(session, LedgerEntry) == 0


def test_approved_refund_counts_after_credit_and_allows_only_the_remainder(
    session, wallet, requested, support, customer, payment
):
    requested.amount = D("60.00")
    session.flush()
    approved_refund = approve(session, requested, support)
    credit(session, approved_refund)

    with pytest.raises(InvalidRefund, match="remaining refundable bill amount"):
        request(session, customer, payment, amount="41.00")

    assert count(session, Refund) == 1
    assert count(session, LedgerEntry, entry_type="RefundCredit") == 1

    remainder = request(session, customer, payment, amount="40.00")
    assert remainder.status == "Requested"
    assert count(session, Refund) == 2


def test_approved_uncredited_refund_still_blocks_a_duplicate_request(
    session, approved, customer, payment
):
    with pytest.raises(DuplicateRefundRequest):
        request(session, customer, payment, amount="1.00")

    assert count(session, Refund) == 1


def test_the_same_customer_can_request_refunds_for_different_payments(
    session, requested, customer, payment2
):
    other = request(session, customer, payment2)
    assert other.status == "Requested"


# ---- approve / reject ----------------------------------------------------------------------
def test_approve_sets_the_decision_fields(session, requested, support):
    refund = approve(session, requested, support, decision_reason="verified")
    assert refund.status == "Approved"
    assert refund.decided_by_user_id == support.id
    assert refund.decided_at.tzinfo is not None
    assert refund.decision_reason == "verified"
    assert refund.credit_ledger_entry_id is None  # not credited yet


def test_approve_does_not_credit_the_wallet(session, wallet, requested, support):
    approve(session, requested, support)
    assert count(session, LedgerEntry) == 0
    assert get_balances(session, wallet.id).available == D("0.00")


def test_approve_writes_an_audit_record(session, requested, support, payment):
    approve(session, requested, support, decision_reason="verified")
    audit = session.scalars(
        select(AuditRecord).where(AuditRecord.action == "ApproveRefund")
    ).one()
    assert audit.who == f"support:{support.id}"
    assert audit.why == "verified"
    assert audit.performed_by_user_id == support.id
    assert audit.payment_id == payment.id


def test_approve_without_a_reason_still_has_an_audit_reason(
    session, requested, support
):
    approve(session, requested, support)
    audit = session.scalars(
        select(AuditRecord).where(AuditRecord.action == "ApproveRefund")
    ).one()
    assert audit.why == "refund approved"


def test_reject_sets_the_decision_fields(session, requested, support):
    refund = reject_refund(
        session,
        refund_id=requested.id,
        decided_by_user_id=support.id,
        decision_reason="already refunded elsewhere",
    )
    assert refund.status == "Rejected"
    assert refund.decided_by_user_id == support.id
    assert refund.decision_reason == "already refunded elsewhere"
    assert refund.credit_ledger_entry_id is None


def test_reject_writes_an_audit_record(session, requested, support):
    reject_refund(
        session,
        refund_id=requested.id,
        decided_by_user_id=support.id,
        decision_reason="not eligible",
    )
    audit = session.scalars(
        select(AuditRecord).where(AuditRecord.action == "RejectRefund")
    ).one()
    assert (audit.who, audit.why) == (f"support:{support.id}", "not eligible")


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_reject_needs_a_reason(session, requested, support, reason):
    with pytest.raises(InvalidRefund):
        reject_refund(
            session,
            refund_id=requested.id,
            decided_by_user_id=support.id,
            decision_reason=reason,
        )
    assert get_refund(session, requested.id).status == "Requested"


def test_only_a_support_employee_can_decide(
    session, requested, customer, agent, support
):
    for user_id in (customer.id, agent.id, 999_999_999):
        with pytest.raises(RefundDecisionNotAllowed):
            approve_refund(session, refund_id=requested.id, decided_by_user_id=user_id)
        with pytest.raises(RefundDecisionNotAllowed):
            reject_refund(
                session,
                refund_id=requested.id,
                decided_by_user_id=user_id,
                decision_reason="x",
            )
    assert get_refund(session, requested.id).status == "Requested"
    assert count(session, AuditRecord) == 0


def test_an_admin_cannot_decide(session, requested):
    admin = User(
        password_hash=hash_password("TestPassword123!"),
        role="Admin",
        full_name="Admin",
        phone_number="01000000005",
        email="admin@example.com",
    )
    session.add(admin)
    session.flush()
    with pytest.raises(RefundDecisionNotAllowed):
        approve_refund(session, refund_id=requested.id, decided_by_user_id=admin.id)


def test_a_blocked_support_employee_cannot_decide(session, requested, support):
    support.status = "Blocked"
    session.flush()
    with pytest.raises(RefundDecisionNotAllowed):
        approve(session, requested, support)


def test_a_refund_can_only_be_decided_once(session, requested, support):
    approve(session, requested, support)
    audits = count(session, AuditRecord)
    with pytest.raises(RefundAlreadyDecided):
        approve(session, requested, support)
    with pytest.raises(RefundAlreadyDecided):
        reject_refund(
            session,
            refund_id=requested.id,
            decided_by_user_id=support.id,
            decision_reason="changed my mind",
        )
    assert get_refund(session, requested.id).status == "Approved"
    assert count(session, AuditRecord) == audits


def test_unknown_refund_is_reported(session, support):
    with pytest.raises(RefundNotFound):
        approve_refund(session, refund_id=999_999_999, decided_by_user_id=support.id)
    with pytest.raises(RefundNotFound):
        get_refund(session, 999_999_999)
    with pytest.raises(RefundNotFound):
        credit_refund(session, refund_id=999_999_999, who="s", why="x")


# ---- credit -------------------------------------------------------------------------------------
def test_credit_adds_the_refund_to_the_available_balance(
    session, wallet, approved, payment
):
    result = credit(session, approved)
    entry = result.entry
    assert result.created is True
    assert entry.entry_type == "RefundCredit"
    assert entry.bucket == "Available"
    assert entry.amount == D("100.00")
    assert entry.wallet_id == wallet.id
    assert entry.payment_id == payment.id
    assert result.refund.credit_ledger_entry_id == entry.id
    assert result.refund.status == "Approved"
    balances = get_balances(session, wallet.id)
    assert (balances.available, balances.held) == (D("100.00"), D("0.00"))


def test_credit_writes_an_audit_record_linked_to_the_entry(session, approved, payment):
    entry = credit(session, approved).entry
    audit = session.get(AuditRecord, entry.audit_record_id)
    assert audit.action == "CreditRefund"
    assert audit.who == "system:refunds"
    assert audit.why == "refund approved"
    assert audit.payment_id == payment.id


def test_only_an_approved_refund_can_be_credited(session, requested, support, wallet):
    with pytest.raises(RefundNotApproved):
        credit(session, requested)
    reject_refund(
        session,
        refund_id=requested.id,
        decided_by_user_id=support.id,
        decision_reason="not eligible",
    )
    with pytest.raises(RefundNotApproved):
        credit(session, requested)
    assert count(session, LedgerEntry) == 0


def test_a_second_credit_returns_the_original_and_adds_nothing(
    session, wallet, approved
):
    first = credit(session, approved)
    rows, audits = count(session, LedgerEntry), count(session, AuditRecord)
    second = credit(session, approved)
    assert (first.created, second.created) == (True, False)
    assert second.entry.id == first.entry.id
    assert count(session, LedgerEntry) == rows == 1
    assert count(session, AuditRecord) == audits
    assert get_balances(session, wallet.id).available == D("100.00")


def test_a_failed_credit_leaves_the_refund_approved_and_retryable(
    session, wallet, approved, monkeypatch
):
    real = ledger_service.create_entry

    def failing(*args, **kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(ledger_service, "create_entry", failing)
    audits = count(session, AuditRecord)
    with pytest.raises(RuntimeError):
        credit(session, approved)
    # nothing was left behind
    refund = get_refund(session, approved.id)
    assert refund.status == "Approved"
    assert refund.credit_ledger_entry_id is None
    assert count(session, LedgerEntry) == 0
    assert count(session, AuditRecord) == audits
    assert get_balances(session, wallet.id).available == D("0.00")

    # retry once the problem is gone: credited exactly once
    monkeypatch.setattr(ledger_service, "create_entry", real)
    retried = credit(session, approved)
    assert retried.created is True
    assert count(session, LedgerEntry, entry_type="RefundCredit") == 1
    assert get_balances(session, wallet.id).available == D("100.00")

    # and a further retry changes nothing
    again = credit(session, approved)
    assert (again.created, again.entry.id) == (False, retried.entry.id)
    assert get_balances(session, wallet.id).available == D("100.00")


def test_a_blocked_customer_still_receives_an_approved_refund(
    session, wallet, customer, approved
):
    customer.status = "Blocked"
    session.flush()
    assert credit(session, approved).created is True


def test_services_do_not_commit(session, requested, support):
    approve(session, requested, support)
    assert session.in_transaction()
    session.rollback()
    assert count(session, Refund) == 0


# ---- concurrency (real committed data, separate connections) --------------------------------
def reset(engine):
    names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def committed(engine, make_payment_fn):
    """A customer with a wallet, a support employee and a Requested refund."""
    reset(engine)
    with Session(engine) as s:
        level = VerificationLevel(name="Basic", daily_limit=D("5000.00"))
        s.add(level)
        s.flush()
        customer = User(
            password_hash=hash_password("TestPassword123!"),
            role="Customer",
            full_name="Concurrent Customer",
            phone_number="01000000009",
            email="concurrent@example.com",
            verification_level_id=level.id,
        )
        support = User(
            password_hash=hash_password("TestPassword123!"),
            role="SupportEmployee",
            full_name="Support",
            phone_number="01000000010",
            email="support2@example.com",
        )
        s.add_all([customer, support])
        s.flush()
        wallet = Wallet(user_id=customer.id)
        s.add(wallet)
        payment = make_payment_fn(s, customer.id, 1)
        payment.state = "Completed"
        s.flush()
        refund = request_refund(
            s,
            payment_id=payment.id,
            customer_id=customer.id,
            amount=D("100.00"),
            reason="concurrent test",
        )
        s.commit()
        ids = {"refund": refund.id, "support": support.id, "wallet": wallet.id}
    yield ids
    reset(engine)


@pytest.fixture
def committed_completed_payment(engine, make_payment_fn):
    reset(engine)
    with Session(engine) as s:
        level = VerificationLevel(name="Basic", daily_limit=D("5000.00"))
        s.add(level)
        s.flush()
        customer = User(
            password_hash=hash_password("TestPassword123!"),
            role="Customer",
            full_name="Concurrent Request Customer",
            phone_number="01000000011",
            email="concurrent-request@example.com",
            verification_level_id=level.id,
        )
        s.add(customer)
        s.flush()
        wallet = Wallet(user_id=customer.id)
        s.add(wallet)
        s.flush()
        payment = make_payment_fn(s, customer.id, 1)
        payment.state = "Completed"
        s.flush()
        ids = {"customer": customer.id, "payment": payment.id}
        s.commit()
    yield ids
    reset(engine)


def run_parallel(engine, jobs):
    barrier = threading.Barrier(len(jobs))

    def worker(job):
        with Session(engine, expire_on_commit=False) as s:
            barrier.wait()
            try:
                result = job(s)
                s.commit()
                return ("ok", result)
            except WalletModuleError as exc:
                s.rollback()
                return ("error", exc)

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(worker, jobs))


def test_concurrent_credits_credit_the_wallet_once(engine, committed):
    with Session(engine) as s:
        approve_refund(
            s, refund_id=committed["refund"], decided_by_user_id=committed["support"]
        )
        s.commit()

    def job(s):
        return credit_refund(
            s, refund_id=committed["refund"], who="system:retry", why="parallel retry"
        )

    results = run_parallel(engine, [job] * 4)
    assert all(kind == "ok" for kind, _ in results)
    assert sorted(r.created for _, r in results) == [False] * 3 + [True]
    with Session(engine) as s:
        assert count(s, LedgerEntry, entry_type="RefundCredit") == 1
        assert get_balances(s, committed["wallet"]).available == D("100.00")


def test_concurrent_approve_and_reject_decide_once(engine, committed):
    refund_id, support_id = committed["refund"], committed["support"]
    approve_job = lambda s: approve_refund(
        s, refund_id=refund_id, decided_by_user_id=support_id
    )
    reject_job = lambda s: reject_refund(
        s, refund_id=refund_id, decided_by_user_id=support_id, decision_reason="no"
    )
    results = run_parallel(engine, [approve_job, reject_job])
    kinds = sorted(type(r).__name__ if kind == "error" else "ok" for kind, r in results)
    assert kinds == ["RefundAlreadyDecided", "ok"]
    with Session(engine) as s:
        assert get_refund(s, refund_id).status in ("Approved", "Rejected")
        decisions = count(s, AuditRecord)
        assert decisions == 1


def test_concurrent_requests_cannot_exceed_the_payment_bill(
    engine, committed_completed_payment
):
    customer_id = committed_completed_payment["customer"]
    payment_id = committed_completed_payment["payment"]

    def job(s):
        return request_refund(
            s,
            payment_id=payment_id,
            customer_id=customer_id,
            amount=D("100.00"),
            reason="concurrent full refund",
        )

    results = run_parallel(engine, [job, job])
    kinds = sorted(
        type(result).__name__ if kind == "error" else "ok"
        for kind, result in results
    )
    assert kinds == ["DuplicateRefundRequest", "ok"]

    with Session(engine) as s:
        refund_rows = s.scalars(
            select(Refund).where(Refund.payment_id == payment_id)
        ).all()
        assert len(refund_rows) == 1
        assert refund_rows[0].amount == D("100.00")
        assert count(s, LedgerEntry) == 0
