"""complete_payment (with its commissions row), fail_payment and the rejection
fields of transition().

Real PostgreSQL, one connection (the `session` fixture is rolled back after
each test). The money is checked through the wallet's public read functions
and by counting ledger_entries and audit_records rows of the payment.

Setup builds a real held payment the same way the pay-a-bill flow will:
create_payment -> FundsHeld (hold_funds) -> SentToBiller (-> Unknown).
"""

import ast
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

import app.modules.payment_processing as payment_processing
import app.modules.payment_processing.payment_outcomes as payment_outcomes
from app.config import RULES
from app.modules.accounts_wallet.models import (
    AuditRecord,
    LedgerEntry,
    SystemAccount,
    Wallet,
)
from app.modules.accounts_wallet.services import (
    get_wallet_balances,
    hold_funds,
    top_up,
)
from app.modules.fees_commissions import Commission, CommissionAlreadyRecorded
from app.modules.fraud_checks.models import FraudRule
from app.modules.payment_processing import (
    Payment,
    PaymentStateChange,
    complete_payment,
    create_payment,
    fail_payment,
    transition,
)
from app.modules.payment_processing.exceptions import (
    InvalidStatusFields,
    PaymentNotFound,
)
from app.modules.payment_processing.state import InvalidTransition

D = Decimal
START_BALANCE = D("200.00")
TRIGGER = "biller:electroco"
FAIL_REASON = "ElectroCo refused: account closed (E42)"

# Every state an outcome must refuse (only SentToBiller and Unknown are allowed).
NOT_OUTCOME_STATES = [
    "Initiated", "FundsHeld", "Completed", "Failed", "Rejected", "Refunded",
]
ALLOWED = {
    "Initiated": ["FundsHeld", "Rejected"],
    "FundsHeld": ["SentToBiller"],
    "SentToBiller": ["Completed", "Failed", "Unknown"],
    "Unknown": ["Completed", "Failed"],
    "Failed": ["Refunded"],
}
ALLOWED_PAIRS = [(src, dst) for src, targets in ALLOWED.items() for dst in targets]
NOT_REJECTED_PAIRS = [(src, dst) for src, dst in ALLOWED_PAIRS if dst != "Rejected"]
NO_REASON_PAIRS = [
    (src, dst) for src, dst in ALLOWED_PAIRS if dst not in ("Rejected", "Failed")
]


# ---- fixtures and helpers -----------------------------------------------------------
@pytest.fixture
def fee_income(session):
    account = SystemAccount(name="Fee Income")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def commission_payer(session):
    account = SystemAccount(name="Commission Payer")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def wallet(session, customer, fee_income):
    """The customer's wallet with START_BALANCE available."""
    wallet = Wallet(user_id=customer.id)
    session.add(wallet)
    session.flush()
    top_up(
        session,
        wallet_id=wallet.id,
        amount=START_BALANCE,
        method="SimulatedCard",
        idempotency_key="setup-top-up",
        who="system:test",
        why="test setup",
    )
    return wallet


@pytest.fixture
def agent_wallet(session, agent, commission_payer):
    wallet = Wallet(user_id=agent.id)
    session.add(wallet)
    session.flush()
    return wallet


@pytest.fixture
def fraud_rule(session):
    rule = FraudRule(rule_type="BlockedAccount")
    session.add(rule)
    session.flush()
    return rule


def held_payment(
    session,
    customer,
    biller_service,
    wallet,
    *,
    state="SentToBiller",
    fee="2.50",
    agent=None,
    key="key-1",
):
    """A payment whose bill + fee is held on the wallet, moved to `state`.

    SentToBiller and Unknown are reached with real transitions. Any other
    state is forced with an UPDATE afterwards (the hold stays), so a wrong
    outcome would visibly move money.
    """
    payment, _ = create_payment(
        session,
        customer_id=customer.id,
        idempotency_key=key,
        biller_service_id=biller_service.id,
        bill_amount=D("100.00"),
        fee=D(fee),
        customer_inputs={"account_number": "12345"},
        agent_id=None if agent is None else agent.id,
    )
    transition(session, payment.id, "FundsHeld", trigger_source="system:test")
    hold_funds(
        session,
        wallet_id=wallet.id,
        payment_id=payment.id,
        amount=payment.bill_amount + payment.fee,
        who="system:test",
        why="test setup",
    )
    transition(session, payment.id, "SentToBiller", trigger_source="system:test")
    if state == "Unknown":
        transition(session, payment.id, "Unknown", trigger_source="system:test")
    elif state != "SentToBiller":
        session.execute(
            update(Payment).where(Payment.id == payment.id).values(state=state)
        )
    return payment


def initiated(session, customer, biller_service, key="key-1"):
    payment, _ = create_payment(
        session,
        customer_id=customer.id,
        idempotency_key=key,
        biller_service_id=biller_service.id,
        bill_amount=D("100.00"),
        fee=D("2.50"),
        customer_inputs={},
    )
    return payment


def in_state(session, customer, biller_service, state):
    payment = initiated(session, customer, biller_service)
    session.execute(update(Payment).where(Payment.id == payment.id).values(state=state))
    return payment


def ledger_count(session, payment_id, entry_type):
    return session.scalar(
        select(func.count())
        .select_from(LedgerEntry)
        .where(LedgerEntry.payment_id == payment_id, LedgerEntry.entry_type == entry_type)
    )


def audit_count(session, payment_id, action):
    return session.scalar(
        select(func.count())
        .select_from(AuditRecord)
        .where(AuditRecord.payment_id == payment_id, AuditRecord.action == action)
    )


def ledger_sum(session, **where):
    conditions = [getattr(LedgerEntry, name) == value for name, value in where.items()]
    return session.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(*conditions)
    )


def history(session, payment_id):
    return session.scalars(
        select(PaymentStateChange)
        .where(PaymentStateChange.payment_id == payment_id)
        .order_by(PaymentStateChange.id)
    ).all()


def snapshot(session, payment_id):
    """Everything an outcome could write, read fresh from the database."""
    row = session.execute(
        select(
            Payment.state,
            Payment.status_reason,
            Payment.rejected_by_fraud_rule_id,
            Payment.biller_reference,
        ).where(Payment.id == payment_id)
    ).one()

    def total(model):
        return session.scalar(select(func.count()).select_from(model))

    return (
        tuple(row),
        total(PaymentStateChange),
        total(LedgerEntry),
        total(AuditRecord),
    )


def balances(session, wallet):
    result = get_wallet_balances(session, wallet.id)
    return result.available, result.held


# ---- package interface -----------------------------------------------------------------
def test_the_outcome_functions_are_exported_from_the_package():
    assert payment_processing.complete_payment is complete_payment
    assert payment_processing.fail_payment is fail_payment
    assert "complete_payment" in payment_processing.__all__
    assert "fail_payment" in payment_processing.__all__


# ---- complete_payment ------------------------------------------------------------------
@pytest.mark.parametrize("start", ["SentToBiller", "Unknown"])
def test_complete_moves_the_money_once_and_writes_one_history_row(
    session, customer, biller_service, wallet, start
):
    payment = held_payment(session, customer, biller_service, wallet, state=start)
    rows_before = len(history(session, payment.id))

    result = complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert result.payment.id == payment.id
    assert result.payment.state == "Completed"
    assert balances(session, wallet) == (D("97.50"), D("0.00"))  # 200 - 102.50
    assert ledger_count(session, payment.id, "Charge") == 1
    assert audit_count(session, payment.id, "SettleFunds") == 1
    assert ledger_count(session, payment.id, "Release") == 0
    rows = history(session, payment.id)
    assert len(rows) == rows_before + 1
    assert (rows[-1].from_state, rows[-1].to_state) == (start, "Completed")
    assert rows[-1].trigger_source == TRIGGER


def test_complete_is_really_written_to_the_database(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)

    complete_payment(session, payment.id, trigger_source=TRIGGER)
    session.expire_all()  # forget the objects: read what was flushed

    assert session.get(Payment, payment.id).state == "Completed"


def test_complete_credits_the_fee_to_fee_income(
    session, customer, biller_service, wallet, fee_income
):
    payment = held_payment(session, customer, biller_service, wallet)

    complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert ledger_sum(session, system_account_id=fee_income.id) == D("2.50")


def test_complete_without_an_agent_pays_no_commission(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)

    result = complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert ledger_count(session, payment.id, "Commission") == 0
    assert result.settlement.commission_credit is None


def test_complete_of_an_agent_payment_pays_40_percent_of_the_fee(
    session, customer, biller_service, wallet, agent, agent_wallet, commission_payer
):
    payment = held_payment(session, customer, biller_service, wallet, agent=agent)

    result = complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert ledger_count(session, payment.id, "Commission") == 2
    assert balances(session, agent_wallet) == (D("1.00"), D("0.00"))  # 40% of 2.50
    assert ledger_sum(session, system_account_id=commission_payer.id) == D("-1.00")
    # the agent's credit row is what the commissions row points to (tests below)
    assert result.settlement.commission_credit.wallet_id == agent_wallet.id
    assert result.settlement.commission_credit.amount == D("1.00")
    assert balances(session, wallet) == (D("97.50"), D("0.00"))  # customer pays


@pytest.mark.parametrize("fee", ["0.00", "0.01"])
def test_complete_of_an_agent_payment_pays_no_commission_when_it_rounds_to_zero(
    session, customer, biller_service, wallet, agent, agent_wallet, fee
):
    """Fee 0: no commission at all. Fee 0.01: 40% is 0.004, rounded to 0.00."""
    payment = held_payment(
        session, customer, biller_service, wallet, agent=agent, fee=fee
    )

    complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert ledger_count(session, payment.id, "Commission") == 0
    assert balances(session, agent_wallet) == (D("0.00"), D("0.00"))
    assert ledger_count(session, payment.id, "Charge") == 1


def test_complete_with_a_zero_fee_writes_no_fee_income(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet, fee="0.00")

    complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert ledger_count(session, payment.id, "FeeIncome") == 0
    assert balances(session, wallet) == (D("100.00"), D("0.00"))


def test_complete_stores_the_biller_reference_when_given(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)

    complete_payment(
        session, payment.id, trigger_source=TRIGGER, biller_reference="ELC-777"
    )
    session.expire_all()

    assert session.get(Payment, payment.id).biller_reference == "ELC-777"


def test_complete_writes_the_reason_to_the_history_and_no_status_reason(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)

    complete_payment(
        session, payment.id, trigger_source=TRIGGER, reason="callback SUCCESS"
    )
    session.expire_all()

    assert history(session, payment.id)[-1].reason == "callback SUCCESS"
    assert session.get(Payment, payment.id).status_reason is None


# ---- fail_payment ----------------------------------------------------------------------
@pytest.mark.parametrize("start", ["SentToBiller", "Unknown"])
def test_fail_releases_the_hold_once_and_ends_refunded(
    session, customer, biller_service, wallet, start
):
    payment = held_payment(session, customer, biller_service, wallet, state=start)
    rows_before = len(history(session, payment.id))

    result = fail_payment(
        session, payment.id, trigger_source=TRIGGER, reason=FAIL_REASON
    )

    assert result.id == payment.id
    assert result.state == "Refunded"
    assert balances(session, wallet) == (START_BALANCE, D("0.00"))  # all back
    assert ledger_count(session, payment.id, "Release") == 2  # Available + Held
    assert audit_count(session, payment.id, "ReleaseFunds") == 1
    assert ledger_count(session, payment.id, "Charge") == 0
    rows = history(session, payment.id)
    assert len(rows) == rows_before + 2  # one row per state change
    assert [(r.from_state, r.to_state) for r in rows[-2:]] == [
        (start, "Failed"),
        ("Failed", "Refunded"),
    ]
    assert {r.trigger_source for r in rows[-2:]} == {TRIGGER}
    assert rows[-2].reason == FAIL_REASON


def test_fail_stores_the_reason_as_status_reason_for_the_sms(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)

    fail_payment(session, payment.id, trigger_source=TRIGGER, reason=FAIL_REASON)
    session.expire_all()

    stored = session.get(Payment, payment.id)
    assert stored.state == "Refunded"
    assert stored.status_reason == FAIL_REASON  # kept through Failed -> Refunded


@pytest.mark.parametrize("bad", ["", "   ", "x" * 256])
def test_fail_with_a_blank_or_too_long_reason_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet, bad
):
    payment = held_payment(session, customer, biller_service, wallet)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidStatusFields):
        fail_payment(session, payment.id, trigger_source=TRIGGER, reason=bad)

    assert snapshot(session, payment.id) == before


# ---- unknown payment -------------------------------------------------------------------
def test_outcomes_on_an_unknown_payment_raise_payment_not_found(session):
    with pytest.raises(PaymentNotFound):
        complete_payment(session, 999_999, trigger_source=TRIGGER)
    with pytest.raises(PaymentNotFound):
        fail_payment(session, 999_999, trigger_source=TRIGGER, reason=FAIL_REASON)


# ---- duplicate and late events: the first one wins ------------------------------------
def test_a_second_success_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)
    complete_payment(session, payment.id, trigger_source=TRIGGER)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        complete_payment(session, payment.id, trigger_source="biller:requery")

    assert snapshot(session, payment.id) == before
    assert ledger_count(session, payment.id, "Charge") == 1


def test_a_second_failure_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)
    fail_payment(session, payment.id, trigger_source=TRIGGER, reason=FAIL_REASON)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        fail_payment(session, payment.id, trigger_source=TRIGGER, reason="again")

    assert snapshot(session, payment.id) == before
    assert ledger_count(session, payment.id, "Release") == 2


def test_a_failure_after_a_success_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)
    complete_payment(session, payment.id, trigger_source=TRIGGER)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        fail_payment(
            session, payment.id, trigger_source="reconciliation", reason=FAIL_REASON
        )

    assert snapshot(session, payment.id) == before
    assert snapshot(session, payment.id)[0][0] == "Completed"
    assert ledger_count(session, payment.id, "Release") == 0


def test_a_success_after_a_failure_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)
    fail_payment(session, payment.id, trigger_source=TRIGGER, reason=FAIL_REASON)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        complete_payment(session, payment.id, trigger_source="biller:topupnet")

    assert snapshot(session, payment.id) == before
    assert snapshot(session, payment.id)[0][0] == "Refunded"
    assert ledger_count(session, payment.id, "Charge") == 0


# ---- outcomes on a state that cannot take one ------------------------------------------
@pytest.mark.parametrize("state", NOT_OUTCOME_STATES)
def test_complete_on_an_invalid_state_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet, state
):
    payment = held_payment(session, customer, biller_service, wallet, state=state)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert snapshot(session, payment.id) == before


@pytest.mark.parametrize("state", NOT_OUTCOME_STATES)
def test_fail_on_an_invalid_state_is_refused_and_writes_nothing(
    session, customer, biller_service, wallet, state
):
    payment = held_payment(session, customer, biller_service, wallet, state=state)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        fail_payment(session, payment.id, trigger_source=TRIGGER, reason=FAIL_REASON)

    assert snapshot(session, payment.id) == before


# ---- transition(): rejection fields ----------------------------------------------------
def test_rejected_stores_the_rule_id_and_the_status_reason_in_the_same_step(
    session, customer, biller_service, fraud_rule
):
    payment = initiated(session, customer, biller_service)

    transition(
        session,
        payment.id,
        "Rejected",
        trigger_source="system:fraud-checks",
        rejected_by_fraud_rule_id=fraud_rule.id,
        status_reason="Account is blocked",
    )
    session.expire_all()

    stored = session.get(Payment, payment.id)
    assert stored.state == "Rejected"
    assert stored.rejected_by_fraud_rule_id == fraud_rule.id
    assert stored.status_reason == "Account is blocked"
    rows = history(session, payment.id)
    assert len(rows) == 2  # creation + this one move
    assert (rows[-1].from_state, rows[-1].to_state) == ("Initiated", "Rejected")


def test_rejected_can_have_a_status_reason_without_a_fraud_rule(
    session, customer, biller_service
):
    """Insufficient funds is a rejection that no fraud rule caused."""
    payment = initiated(session, customer, biller_service)

    transition(
        session,
        payment.id,
        "Rejected",
        trigger_source="system:payments",
        status_reason="Insufficient funds",
    )
    session.expire_all()

    stored = session.get(Payment, payment.id)
    assert (stored.rejected_by_fraud_rule_id, stored.status_reason) == (
        None,
        "Insufficient funds",
    )


def test_failed_stores_the_status_reason(session, customer, biller_service):
    payment = in_state(session, customer, biller_service, "SentToBiller")

    transition(
        session,
        payment.id,
        "Failed",
        trigger_source=TRIGGER,
        status_reason=FAIL_REASON,
    )
    session.expire_all()

    assert session.get(Payment, payment.id).status_reason == FAIL_REASON


@pytest.mark.parametrize("src, dst", NOT_REJECTED_PAIRS)
def test_a_move_other_than_rejected_cannot_set_the_rule_id(
    session, customer, biller_service, fraud_rule, src, dst
):
    payment = in_state(session, customer, biller_service, src)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidStatusFields):
        transition(
            session,
            payment.id,
            dst,
            trigger_source="system:test",
            rejected_by_fraud_rule_id=fraud_rule.id,
        )

    assert snapshot(session, payment.id) == before


@pytest.mark.parametrize("src, dst", NO_REASON_PAIRS)
def test_only_rejected_and_failed_can_set_the_status_reason(
    session, customer, biller_service, src, dst
):
    payment = in_state(session, customer, biller_service, src)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidStatusFields):
        transition(
            session,
            payment.id,
            dst,
            trigger_source="system:test",
            status_reason="should not be stored",
        )

    assert snapshot(session, payment.id) == before


@pytest.mark.parametrize("bad", ["", "   ", "x" * 256])
def test_a_blank_or_too_long_status_reason_is_refused(
    session, customer, biller_service, bad
):
    payment = initiated(session, customer, biller_service)
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidStatusFields):
        transition(
            session,
            payment.id,
            "Rejected",
            trigger_source="system:test",
            status_reason=bad,
        )

    assert snapshot(session, payment.id) == before


def test_rejection_fields_on_a_forbidden_move_raise_invalid_transition(
    session, customer, biller_service, fraud_rule
):
    """The fields are valid for Rejected, but Completed cannot be rejected."""
    payment = in_state(session, customer, biller_service, "Completed")
    before = snapshot(session, payment.id)

    with pytest.raises(InvalidTransition):
        transition(
            session,
            payment.id,
            "Rejected",
            trigger_source="system:test",
            rejected_by_fraud_rule_id=fraud_rule.id,
            status_reason="too late",
        )

    assert snapshot(session, payment.id) == before


# ---- complete_payment: the commissions row (Fees and Commissions) ---------------------
def commissions_of(session, payment_id):
    return session.scalars(
        select(Commission).where(Commission.payment_id == payment_id)
    ).all()


def test_payment_outcomes_uses_only_the_fees_package_interface():
    """calculate_commission and record_commission come from the package, no submodule."""
    tree = ast.parse(Path(payment_outcomes.__file__).read_text(encoding="utf-8"))
    fees_imports = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("app.modules.fees_commissions")
    ]

    assert [node.module for node in fees_imports] == ["app.modules.fees_commissions"]
    names = {alias.name for alias in fees_imports[0].names}
    assert {"calculate_commission", "record_commission"} <= names


def test_complete_of_an_agent_payment_writes_one_commission_linked_to_the_credit_row(
    session, customer, biller_service, wallet, agent, agent_wallet, commission_payer
):
    payment = held_payment(session, customer, biller_service, wallet, agent=agent)

    result = complete_payment(session, payment.id, trigger_source=TRIGGER)

    credit = result.settlement.commission_credit
    rows = commissions_of(session, payment.id)
    assert len(rows) == 1
    row = rows[0]
    assert row.ledger_entry_id == credit.id  # the agent's credit row ...
    assert credit.wallet_id == agent_wallet.id  # ... in the agent's wallet
    assert row.agent_id == agent.id
    assert row.amount == D("1.00") == credit.amount  # 40% of the 2.50 fee
    assert row.rate == RULES.agent_commission_rate
    assert row.credited_at == credit.created_at  # the settlement time
    assert result.commission is row


def test_complete_of_a_customer_payment_writes_no_commission(
    session, customer, biller_service, wallet
):
    payment = held_payment(session, customer, biller_service, wallet)

    result = complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert commissions_of(session, payment.id) == []
    assert result.commission is None


@pytest.mark.parametrize("fee", ["0.00", "0.01"])
def test_complete_of_an_agent_payment_writes_no_commission_when_none_was_paid(
    session, customer, biller_service, wallet, agent, agent_wallet, fee
):
    """Fee 0: no commission at all. Fee 0.01: 40% is 0.004, rounded to 0.00."""
    payment = held_payment(
        session, customer, biller_service, wallet, agent=agent, fee=fee
    )

    result = complete_payment(session, payment.id, trigger_source=TRIGGER)

    assert commissions_of(session, payment.id) == []
    assert result.commission is None


def test_a_failure_in_record_commission_undoes_the_settlement_too(
    session, customer, biller_service, wallet, agent, agent_wallet, commission_payer,
    monkeypatch,
):
    payment = held_payment(session, customer, biller_service, wallet, agent=agent)
    before = snapshot(session, payment.id)
    wallet_before = balances(session, wallet)

    def broken_record_commission(*args, **kwargs):
        raise CommissionAlreadyRecorded("simulated failure after settle_funds")

    monkeypatch.setattr(payment_outcomes, "record_commission", broken_record_commission)

    with pytest.raises(CommissionAlreadyRecorded):
        complete_payment(session, payment.id, trigger_source=TRIGGER)

    # same state, history, ledger and audit rows as before: settle_funds was undone
    after = snapshot(session, payment.id)
    assert after == before
    assert after[0][0] == "SentToBiller"
    assert balances(session, wallet) == wallet_before  # the hold is still held
    assert balances(session, agent_wallet) == (D("0.00"), D("0.00"))
    assert commissions_of(session, payment.id) == []
