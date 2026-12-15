"""pay_bill: steps 2 to 7 of the Pay a Bill sequence diagram, at service level.

Stage 1 covers hard cases 1 (same key twice), 2 (biller timeout -> Unknown)
and 3 (biller refusal -> Failed, Refunded, reason kept), the rejection reasons,
and the two injected functions (fraud_check, on_outcome). Hard case 4 (real
parallel sessions) is stage 2; TopUpNet's PENDING and its callback are stage 3.

The money is checked through the wallet's public read functions and by
counting the payment's ledger rows.
"""

import ast
import dataclasses
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select

import app.modules.payment_processing.pay_flow as pay_flow
from app.config import RULES
from app.modules.accounts_wallet.models import LedgerEntry
from app.modules.accounts_wallet.services import get_wallet_balances
from app.modules.fraud_checks.models import FraudRule
from app.modules.fraud_checks.rules.checks import FraudDecision
from app.modules.payment_processing import (
    Payment,
    PaymentCheckRequest,
    PaymentOutcome,
    PaymentRequestInvalid,
    PaymentStateChange,
    inquire_bill,
    pay_bill,
)
from app.modules.payment_processing.tests.pay_flow.support import (
    BILL,
    BILLER_REFERENCE,
    METER,
    REFUSAL_REASON,
    START_BALANCE,
    add_service,
)

D = Decimal
TODAY = date(2026, 12, 15)
TOTAL = D("352.50")
KEY = "key-1"


@dataclass(frozen=True)
class Decision:
    """Shaped like Member 2's FraudDecision, plus the rule_id we asked her to add."""

    rejected: bool
    reason: str | None = None
    rule_type: str | None = None
    rule_id: int | None = None


# ---- helpers ------------------------------------------------------------------------
def inquiry_for(session, service, get_adapter, fake_biller, amount=BILL):
    fake_biller.bill_amount = amount
    inquiry = inquire_bill(
        session,
        biller_service_id=service.id,
        customer_inputs={"meter_number": METER},
        today=TODAY,
        get_adapter=get_adapter,
    )
    fake_biller.inquiries.clear()  # only the pay step's calls matter below
    return inquiry


def pay(session_factory, inquiry, customer, get_adapter, key=KEY, **extra):
    return pay_bill(
        session_factory,
        inquiry=inquiry,
        customer_id=customer.id,
        idempotency_key=key,
        get_adapter=get_adapter,
        **extra,
    )


def stored(session, reference):
    session.expire_all()  # the flow wrote through other sessions
    return session.scalars(select(Payment).where(Payment.reference == reference)).one()


def ledger_count(session, payment_id, entry_type=None):
    query = select(func.count()).select_from(LedgerEntry).where(
        LedgerEntry.payment_id == payment_id
    )
    if entry_type is not None:
        query = query.where(LedgerEntry.entry_type == entry_type)
    return session.scalar(query)


def history(session, payment_id):
    return list(
        session.scalars(
            select(PaymentStateChange.to_state)
            .where(PaymentStateChange.payment_id == payment_id)
            .order_by(PaymentStateChange.id)
        )
    )


def balances(session, wallet):
    session.expire_all()
    return get_wallet_balances(session, wallet.id)


@pytest.fixture
def inquiry(session, meter_service, get_fake_adapter, fake_biller):
    return inquiry_for(session, meter_service, get_fake_adapter, fake_biller)


# ---- the biller confirms ----------------------------------------------------------------
def test_confirmed_payment_is_completed_and_charged_once(
    session, customer, wallet, inquiry, session_factory, get_fake_adapter, record_outcome
):
    result, created = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )

    assert created is True
    assert isinstance(result, PaymentOutcome)
    payment = stored(session, result.reference)
    assert payment.state == "Completed" == result.state
    assert payment.biller_reference == BILLER_REFERENCE
    assert (payment.bill_amount, payment.fee) == (BILL, D("2.50"))
    assert payment.customer_inputs == {"meter_number": METER}
    assert ledger_count(session, payment.id, "Charge") == 1
    after = balances(session, wallet)
    assert (after.available, after.held) == (START_BALANCE - TOTAL, D("0.00"))


def test_biller_gets_reference_account_and_bill_amount_once(
    customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter, adapter_keys
):
    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter)

    # the bill amount only: the fee is PayLink's, not the biller's
    assert fake_biller.payments == [(result.reference, METER, BILL)]
    assert fake_biller.inquiries == []  # pay_bill trusts the inquiry (Q1)
    assert adapter_keys[-1] == "electroco"


def test_payment_is_sent_to_biller_with_the_money_held_before_the_call(
    customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter
):
    pay(session_factory, inquiry, customer, get_fake_adapter)

    assert fake_biller.seen_during_pay == [("SentToBiller", TOTAL)]


def test_completed_payment_history_follows_the_life_cycle(
    session, customer, wallet, inquiry, session_factory, get_fake_adapter
):
    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter)

    assert history(session, result.payment_id) == [
        "Initiated", "FundsHeld", "SentToBiller", "Completed",
    ]


def test_agent_payment_holds_the_customer_wallet_and_pays_the_commission(
    session, customer, wallet, agent, agent_wallet, inquiry, session_factory, get_fake_adapter
):
    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter, agent_id=agent.id)

    payment = stored(session, result.reference)
    assert payment.state == "Completed"
    assert payment.agent_id == agent.id == result.agent_id
    assert balances(session, wallet).available == START_BALANCE - TOTAL
    assert balances(session, agent_wallet).available == D("1.00")  # 40% of 2.50, US-17


# ---- hard case 1: the same idempotency key twice ------------------------------------------
def test_same_key_twice_gives_one_payment_one_hold_one_biller_call(
    session, customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter, outcomes,
    record_outcome,
):
    first, first_created = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )
    second, second_created = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )

    assert (first_created, second_created) == (True, False)
    assert second == first  # the first result, same reference and state
    assert session.scalar(select(func.count()).select_from(Payment)) == 1
    assert ledger_count(session, first.payment_id, "Hold") == 2  # one hold: Available and Held
    assert ledger_count(session, first.payment_id, "Charge") == 1
    assert len(fake_biller.payments) == 1
    assert len(outcomes) == 1  # the repeat sends no second SMS
    assert balances(session, wallet).available == START_BALANCE - TOTAL


def test_same_key_with_a_different_inquiry_still_returns_the_first_payment(
    session, customer, wallet, meter_service, inquiry, session_factory, fake_biller,
    get_fake_adapter,
):
    first, _ = pay(session_factory, inquiry, customer, get_fake_adapter)
    other = inquiry_for(session, meter_service, get_fake_adapter, fake_biller, D("20.00"))

    second, created = pay(session_factory, other, customer, get_fake_adapter)

    assert created is False
    assert second.reference == first.reference
    assert second.bill_amount == BILL
    assert len(fake_biller.payments) == 1


# ---- hard case 2: no answer within 10 seconds ------------------------------------------------
def test_timeout_leaves_the_payment_unknown_with_the_money_held(
    session, customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter,
    record_outcome, outcomes,
):
    fake_biller.mode = "timeout"
    before = datetime.now(UTC)

    result, _ = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )

    after = datetime.now(UTC)
    payment = stored(session, result.reference)
    assert payment.state == "Unknown" == result.state
    assert payment.requery_count == 0
    first_delay = timedelta(minutes=RULES.requery_delays_minutes[0])
    assert before + first_delay <= payment.next_requery_at <= after + first_delay
    assert payment.status_reason is None  # Unknown is not explained as a failure
    money = balances(session, wallet)
    assert (money.available, money.held) == (START_BALANCE - TOTAL, TOTAL)
    assert ledger_count(session, payment.id, "Release") == 0
    assert ledger_count(session, payment.id, "Charge") == 0
    assert [o.state for o in outcomes] == ["Unknown"]  # "being processed"
    assert history(session, payment.id)[-1] == "Unknown"


# ---- hard case 3: the biller refuses --------------------------------------------------------
def test_refusal_fails_releases_once_refunds_and_keeps_the_reason(
    session, customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter,
    record_outcome, outcomes,
):
    fake_biller.mode = "refuse"

    result, _ = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )

    payment = stored(session, result.reference)
    assert payment.state == "Refunded" == result.state
    assert payment.status_reason == REFUSAL_REASON == result.status_reason
    assert ledger_count(session, payment.id, "Release") == 2  # one release: Held and Available
    assert ledger_count(session, payment.id, "Charge") == 0
    money = balances(session, wallet)
    assert (money.available, money.held) == (START_BALANCE, D("0.00"))
    assert history(session, payment.id)[-2:] == ["Failed", "Refunded"]
    assert [(o.state, o.status_reason) for o in outcomes] == [("Refunded", REFUSAL_REASON)]


# ---- rejections ------------------------------------------------------------------------------
def assert_rejected_untouched(session, wallet, fake_biller, result, reason):
    payment = stored(session, result.reference)
    assert payment.state == "Rejected" == result.state
    assert payment.status_reason == reason == result.status_reason
    assert ledger_count(session, payment.id) == 0  # nothing held, nothing charged
    assert balances(session, wallet).available == START_BALANCE
    assert fake_biller.payments == []
    assert history(session, payment.id) == ["Initiated", "Rejected"]


def test_insufficient_funds_is_rejected(
    session, customer, meter_service, session_factory, fake_biller, get_fake_adapter, wallet,
    record_outcome, outcomes,
):
    inquiry = inquiry_for(session, meter_service, get_fake_adapter, fake_biller, D("600.00"))

    result, created = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )

    assert created is True
    assert_rejected_untouched(session, wallet, fake_biller, result, "insufficient funds")
    assert [o.state for o in outcomes] == ["Rejected"]


@pytest.mark.parametrize(
    ("min_amount", "max_amount", "bill", "reason"),
    [
        ("5.00", "10000.00", "4.00", "amount is below the 5 EGP minimum"),
        ("5.00", "10000.00", "10500.00", "amount is above the 10,000 EGP maximum"),
        ("20.00", "10000.00", "10.00", "amount is below the 20 EGP minimum"),
        ("5.00", "1000.50", "1200.00", "amount is above the 1,000.50 EGP maximum"),
    ],
)
def test_amount_outside_the_service_limits_is_rejected_with_the_limit_in_the_reason(
    session, customer, wallet, session_factory, fake_biller, get_fake_adapter,
    min_amount, max_amount, bill, reason,
):
    service = add_service(session, min_amount=D(min_amount), max_amount=D(max_amount))
    inquiry = inquiry_for(session, service, get_fake_adapter, fake_biller, D(bill))

    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter)

    assert_rejected_untouched(session, wallet, fake_biller, result, reason)


def test_limits_are_read_again_at_pay_time(
    session, customer, wallet, meter_service, inquiry, session_factory, fake_biller,
    get_fake_adapter,
):
    meter_service.max_amount = D("300.00")  # the admin lowered it after the inquiry
    session.flush()

    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter)

    assert_rejected_untouched(
        session, wallet, fake_biller, result, "amount is above the 300 EGP maximum"
    )


def test_blocked_account_is_rejected(
    session, customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter
):
    customer.status = "Blocked"
    session.flush()

    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter)

    assert_rejected_untouched(session, wallet, fake_biller, result, "account is blocked")


def test_service_disabled_after_the_inquiry_is_refused_without_a_payment(
    session, customer, wallet, meter_service, inquiry, session_factory, fake_biller,
    get_fake_adapter,
):
    meter_service.is_active = False
    session.flush()

    with pytest.raises(PaymentRequestInvalid, match="service is not available"):
        pay(session_factory, inquiry, customer, get_fake_adapter)
    assert session.scalar(select(func.count()).select_from(Payment)) == 0
    assert fake_biller.payments == []


# ---- the injected fraud check ------------------------------------------------------------------
def test_fraud_check_gets_the_session_and_the_payment_details(
    customer, wallet, meter_service, inquiry, session_factory, get_fake_adapter
):
    calls = []

    def fraud_check(db, request):
        calls.append((db, request))
        return Decision(rejected=False)

    before = datetime.now(UTC)
    pay(session_factory, inquiry, customer, get_fake_adapter, fraud_check=fraud_check)

    [(given_session, request)] = calls
    assert given_session is not None
    assert isinstance(request, PaymentCheckRequest)
    assert request.customer_id == customer.id
    assert request.agent_id is None
    assert request.biller_service_id == meter_service.id
    assert (request.bill_amount, request.fee, request.total) == (BILL, D("2.50"), TOTAL)
    assert before <= request.now <= datetime.now(UTC)


def test_fraud_rejection_stores_the_reason_and_the_rule_and_holds_nothing(
    session, customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter
):
    rule = FraudRule(rule_type="DailyLimit")
    session.add(rule)
    session.flush()

    def fraud_check(db, request):
        return Decision(True, "daily limit exceeded", "DailyLimit", rule_id=rule.id)

    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter, fraud_check=fraud_check)

    assert_rejected_untouched(session, wallet, fake_biller, result, "daily limit exceeded")
    assert stored(session, result.reference).rejected_by_fraud_rule_id == rule.id


def test_fraud_decision_without_rule_id_is_accepted(
    session, customer, wallet, inquiry, session_factory, fake_biller, get_fake_adapter
):
    """Member 2's FraudDecision has no rule_id yet; the flow must still work with it."""

    def fraud_check(db, request):
        return FraudDecision(True, "daily limit exceeded", "DailyLimit")

    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter, fraud_check=fraud_check)

    assert_rejected_untouched(session, wallet, fake_biller, result, "daily limit exceeded")
    assert stored(session, result.reference).rejected_by_fraud_rule_id is None


# ---- the injected outcome notification ------------------------------------------------------
def test_on_outcome_gets_a_frozen_summary_of_the_final_payment(
    customer, wallet, inquiry, session_factory, get_fake_adapter, record_outcome, outcomes
):
    result, _ = pay(
        session_factory, inquiry, customer, get_fake_adapter, on_outcome=record_outcome
    )

    [outcome] = outcomes
    assert outcome == result
    assert outcome.customer_id == customer.id
    assert outcome.state == "Completed"
    assert outcome.biller_reference == BILLER_REFERENCE
    with pytest.raises(dataclasses.FrozenInstanceError):
        outcome.state = "Failed"


def test_failing_on_outcome_never_changes_the_payment(
    session, customer, wallet, inquiry, session_factory, get_fake_adapter, caplog
):
    def broken(outcome):
        raise RuntimeError("SMS provider down")

    with caplog.at_level(logging.ERROR):
        result, _ = pay(session_factory, inquiry, customer, get_fake_adapter, on_outcome=broken)

    assert result.state == "Completed"
    assert stored(session, result.reference).state == "Completed"
    assert balances(session, wallet).available == START_BALANCE - TOTAL
    assert any(result.reference in record.getMessage() for record in caplog.records)


def test_defaults_allow_the_payment_and_notify_nobody(
    session, customer, wallet, inquiry, session_factory, get_fake_adapter
):
    result, _ = pay(session_factory, inquiry, customer, get_fake_adapter)

    assert stored(session, result.reference).state == "Completed"


# ---- module boundaries ------------------------------------------------------------------------
ALLOWED_FOREIGN_IMPORTS = {
    "app.modules.accounts_wallet.services",
    "app.modules.biller_catalog",
    "app.modules.biller_integration",
    "app.modules.fees_commissions",
}


def test_pay_flow_uses_other_modules_only_through_their_package_interface():
    tree = ast.parse(Path(pay_flow.__file__).read_text(encoding="utf-8"))
    foreign = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("app.modules.")
        and not node.module.startswith("app.modules.payment_processing")
    }

    assert foreign <= ALLOWED_FOREIGN_IMPORTS
    assert "app.modules.biller_catalog" in foreign  # catalog read through its queries
