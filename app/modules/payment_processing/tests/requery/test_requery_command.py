"""RequeryPaymentCommand: one re-query job for one Unknown payment (Command pattern).

Agreed rules (brief: re-query at 1, 5 and 15 minutes after the payment became
Unknown, then wait for reconciliation; Unknown is never refunded automatically):
  - RequeryPaymentCommand(payment_id, now=..., get_adapter=...) only stores the
    job; nothing is read or called until execute(session).
  - execute locks the payment, skips it (writes nothing, asks nobody) when it
    is no longer Unknown or is not due (next_requery_at empty or after now),
    then asks the biller with query_status:
      SUCCESS  -> complete_payment (hold settled, biller_reference stored)
      FAILED   -> fail_payment (hold released, Refunded; the biller's reason,
                  or QUERY_FAILED_REASON when it gave none)
      anything else (UNKNOWN, PENDING, BillerUnavailableError, a timeout or
      any other error of the call) -> still Unknown, money still held,
      requery_count + 1, next_requery_at from the schedule (None after the
      3rd try: the payment then waits for reconciliation).
  - Every try adds 1 to requery_count; a settled payment gets next_requery_at None.
  - The trigger_source of every history row is REQUERY_TRIGGER ("scheduler:requery").
  - execute returns the PaymentOutcome when the payment was completed or
    failed (so the runner can notify), else None. It never commits.
"""

from datetime import timedelta

import pytest

import app.modules.payment_processing as payment_processing
from app.modules.biller_integration import (
    BillerOutcome,
    BillerResult,
    BillerUnavailableError,
)
from app.modules.payment_processing import (
    PaymentOutcome,
    RequeryPaymentCommand,
    complete_payment,
    fail_payment,
)
from app.modules.payment_processing.requery import (
    QUERY_FAILED_REASON,
    REQUERY_TRIGGER,
)
from app.modules.payment_processing.tests.requery.support import (
    BILLER_REFERENCE,
    HELD,
    REFUSAL_REASON,
    START_BALANCE,
    T0,
    fresh,
    held_for,
    history,
    ledger_count,
    minutes,
    refused,
    success,
)
from app.modules.accounts_wallet.services import get_wallet_balances

NOW = T0 + minutes(1)  # the first re-query is due


def run(session, payment, adapter_factory, now=NOW):
    return RequeryPaymentCommand(payment.id, now=now, get_adapter=adapter_factory).execute(
        session
    )


# ---- the command object ----------------------------------------------------------------
def test_the_scheduler_pieces_are_exported_from_the_package():
    for name in (
        "RequeryPaymentCommand",
        "run_due_requeries",
        "sweep_stale_sent_to_biller",
        "outcome_of",  # Reconciliation builds its notifications with it
    ):
        assert name in payment_processing.__all__, name
    assert REQUERY_TRIGGER == "scheduler:requery"


def test_making_the_command_reads_and_calls_nothing(new_unknown, adapter_keys, biller):
    payment = new_unknown()

    command = RequeryPaymentCommand(payment.id, now=NOW, get_adapter=lambda key: biller)

    assert command.payment_id == payment.id
    assert biller.queried == []
    assert adapter_keys == []


def test_the_adapter_is_chosen_by_the_services_integration_key(
    session, new_unknown, adapter_factory, adapter_keys, biller
):
    payment = new_unknown()

    run(session, payment, adapter_factory)

    assert adapter_keys == ["testbiller"]
    assert biller.queried == [payment.reference]


# ---- SUCCESS -> Completed --------------------------------------------------------------
def test_success_completes_the_payment_and_settles_the_hold_once(
    session, wallet, new_unknown, adapter_factory, biller
):
    payment = new_unknown()
    biller.answers[payment.reference] = success()

    outcome = run(session, payment, adapter_factory)

    now = fresh(session, payment.id)
    assert now.state == "Completed"
    assert now.biller_reference == BILLER_REFERENCE
    assert now.requery_count == 1
    assert now.next_requery_at is None
    assert ledger_count(session, payment.id, "Charge") == 1
    assert held_for(session, wallet.id, payment.id) == 0
    assert history(session, payment.id)[-1] == ("Completed", REQUERY_TRIGGER)
    assert isinstance(outcome, PaymentOutcome)
    assert outcome.state == "Completed"
    assert outcome.reference == payment.reference


# ---- FAILED -> Failed -> Refunded ------------------------------------------------------
def test_failed_fails_the_payment_and_releases_the_hold(
    session, wallet, new_unknown, adapter_factory, biller
):
    payment = new_unknown()
    biller.answers[payment.reference] = refused()

    outcome = run(session, payment, adapter_factory)

    now = fresh(session, payment.id)
    assert now.state == "Refunded"
    assert now.status_reason == REFUSAL_REASON
    assert now.requery_count == 1
    assert now.next_requery_at is None
    assert held_for(session, wallet.id, payment.id) == 0
    assert get_wallet_balances(session, wallet.id).available == START_BALANCE
    assert history(session, payment.id)[-2:] == [
        ("Failed", REQUERY_TRIGGER),
        ("Refunded", REQUERY_TRIGGER),
    ]
    assert outcome.state == "Refunded"
    assert outcome.status_reason == REFUSAL_REASON


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_a_failure_without_a_reason_gets_the_fallback_reason(
    session, new_unknown, adapter_factory, biller, reason
):
    payment = new_unknown()
    biller.answers[payment.reference] = refused(reason)

    run(session, payment, adapter_factory)

    assert fresh(session, payment.id).status_reason == QUERY_FAILED_REASON


# ---- still unknown ---------------------------------------------------------------------
STILL_UNKNOWN_ANSWERS = {
    "unknown": BillerResult(BillerOutcome.UNKNOWN, reason="The biller is unreachable"),
    "pending": BillerResult(BillerOutcome.PENDING, reason="Still processing"),
    "unavailable": BillerUnavailableError("connection refused"),
    "timeout": TimeoutError("no answer in 10 seconds"),
    "adapter bug": RuntimeError("unexpected"),
}


@pytest.mark.parametrize("answer", STILL_UNKNOWN_ANSWERS.values(), ids=STILL_UNKNOWN_ANSWERS)
def test_no_final_answer_keeps_the_payment_unknown_and_schedules_the_next_try(
    session, wallet, new_unknown, adapter_factory, biller, answer
):
    payment = new_unknown()
    rows_before = history(session, payment.id)
    biller.answers[payment.reference] = answer

    outcome = run(session, payment, adapter_factory)

    now = fresh(session, payment.id)
    assert now.state == "Unknown"
    assert now.requery_count == 1
    assert now.next_requery_at == T0 + minutes(5)
    assert held_for(session, wallet.id, payment.id) == HELD  # money stays held
    assert history(session, payment.id) == rows_before  # no state change, no row
    assert outcome is None


@pytest.mark.parametrize(
    ("tries_before", "next_at"),
    [(0, T0 + minutes(5)), (1, T0 + minutes(15)), (2, None)],
)
def test_the_next_try_is_counted_from_when_the_payment_became_unknown(
    session, new_unknown, adapter_factory, tries_before, next_at
):
    payment = new_unknown(requery_count=tries_before)
    late = T0 + timedelta(hours=3)  # the runner was late: the schedule still counts from T0

    run(session, payment, adapter_factory, now=late)

    now = fresh(session, payment.id)
    assert now.requery_count == tries_before + 1
    assert now.next_requery_at == next_at


def test_after_the_third_try_the_payment_waits_for_reconciliation_and_is_never_refunded(
    session, wallet, new_unknown, adapter_factory
):
    payment = new_unknown(requery_count=2)

    run(session, payment, adapter_factory, now=T0 + minutes(15))

    now = fresh(session, payment.id)
    assert now.state == "Unknown"
    assert now.requery_count == 3
    assert now.next_requery_at is None
    assert held_for(session, wallet.id, payment.id) == HELD
    assert ledger_count(session, payment.id, "Release") == 0


# ---- skipped ---------------------------------------------------------------------------
def complete_by_callback(session, payment_id):
    complete_payment(session, payment_id, trigger_source="biller:testbiller:callback")


def fail_by_reconciliation(session, payment_id):
    fail_payment(session, payment_id, trigger_source="reconciliation", reason="not listed")


@pytest.mark.parametrize("settle", [complete_by_callback, fail_by_reconciliation])
def test_a_payment_that_is_no_longer_unknown_is_skipped_and_nothing_is_written(
    session, new_unknown, adapter_factory, biller, settle
):
    payment = new_unknown()
    settle(session, payment.id)
    session.flush()
    before = fresh(session, payment.id)
    state, count, rows = before.state, before.requery_count, history(session, payment.id)

    outcome = run(session, payment, adapter_factory)

    after = fresh(session, payment.id)
    assert outcome is None
    assert biller.queried == []
    assert (after.state, after.requery_count) == (state, count)
    assert history(session, payment.id) == rows


@pytest.mark.parametrize(
    "next_at",
    [NOW + timedelta(seconds=1), None],
    ids=["not due yet", "waiting for reconciliation"],
)
def test_an_unknown_payment_that_is_not_due_is_skipped(
    session, new_unknown, adapter_factory, biller, next_at
):
    payment = new_unknown(requery_count=1, next_at=next_at)

    outcome = run(session, payment, adapter_factory)

    after = fresh(session, payment.id)
    assert outcome is None
    assert biller.queried == []
    assert after.requery_count == 1
    assert after.next_requery_at == next_at


def test_a_payment_due_exactly_now_is_queried(session, new_unknown, adapter_factory, biller):
    payment = new_unknown()  # next_requery_at == T0 + 1 minute == NOW

    run(session, payment, adapter_factory, now=NOW)

    assert biller.queried == [payment.reference]
