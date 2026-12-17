"""due_requery_ids and run_due_requeries: the jobs that are due, each run in
its own session and transaction.

Agreed rules:
  - Due = state Unknown and next_requery_at <= now, earliest first (then by id).
    A payment with next_requery_at empty waits for reconciliation; a payment
    that is not Unknown is never due, even with a leftover next_requery_at.
  - run_due_requeries(session_factory, now, *, adapter_factory, on_outcome)
    runs one RequeryPaymentCommand per due payment, each in its own session,
    committed on its own. A job that raises is logged (ERROR, with the payment
    id), rolled back and skipped; the other jobs still run.
  - After a job's commit, on_outcome is called with the PaymentOutcome of a
    payment the job completed or failed. Not for a payment still Unknown or
    skipped. An on_outcome that raises is logged and changes nothing.
  - It returns the ids of the jobs that ran to the end (committed), in order.
"""

import logging

from sqlalchemy import update

import app.modules.payment_processing as payment_processing
import app.modules.payment_processing.requery as requery
from app.modules.payment_processing import Payment, complete_payment, run_due_requeries
from app.modules.payment_processing.requery import due_requery_ids
from app.modules.payment_processing.tests.pay_flow.support import add_service
from app.modules.payment_processing.tests.requery.support import (
    T0,
    fresh,
    minutes,
    refused,
    success,
)

NOW = T0 + minutes(1)


def test_run_due_requeries_is_exported_from_the_package():
    assert "run_due_requeries" in payment_processing.__all__


# ---- which jobs are due ----------------------------------------------------------------
def test_only_unknown_payments_whose_time_has_come_are_due_earliest_first(
    session, new_unknown
):
    later = new_unknown(since=T0 - minutes(1))  # due at T0
    earlier = new_unknown(since=T0 - minutes(5))  # due at T0 - 4 minutes
    exactly_now = new_unknown()  # due at NOW
    not_yet = new_unknown(since=T0 + minutes(1))  # due at NOW + 1 minute
    waiting = new_unknown(requery_count=3)  # next_requery_at None
    settled = new_unknown()
    complete_payment(session, settled.id, trigger_source="biller:testbiller:callback")
    session.execute(  # a leftover time on a payment that is no longer Unknown
        update(Payment).where(Payment.id == settled.id).values(next_requery_at=T0)
    )
    session.flush()

    due = due_requery_ids(session, NOW)

    assert due == [earlier.id, later.id, exactly_now.id]
    assert not_yet.id not in due and waiting.id not in due


# ---- running them ----------------------------------------------------------------------
def test_every_due_job_runs_and_is_committed(
    session, session_factory, new_unknown, adapter_factory, biller
):
    first = new_unknown(since=T0 - minutes(1))
    second = new_unknown()
    biller.answers[first.reference] = success()

    ran = run_due_requeries(session_factory, NOW, adapter_factory=adapter_factory)

    assert ran == [first.id, second.id]
    assert fresh(session, first.id).state == "Completed"
    assert fresh(session, second.id).requery_count == 1
    assert biller.queried == [first.reference, second.reference]


def test_no_due_jobs_does_nothing(session_factory, new_unknown, adapter_factory, biller):
    new_unknown(since=T0 + minutes(10))

    assert run_due_requeries(session_factory, NOW, adapter_factory=adapter_factory) == []
    assert biller.queried == []


def test_one_bad_job_is_logged_and_rolled_back_and_the_others_still_run(
    session, session_factory, new_unknown, adapter_factory, biller, caplog
):
    broken_service = add_service(session, biller_name="BrokenCo", integration_key="broken")
    bad = new_unknown(service=broken_service, since=T0 - minutes(1))  # runs first
    good = new_unknown()
    biller.answers[good.reference] = success()

    def factory(integration_key):
        if integration_key == "broken":
            raise RuntimeError("no adapter for this biller")
        return adapter_factory(integration_key)

    with caplog.at_level(logging.ERROR, logger=requery.__name__):
        ran = run_due_requeries(session_factory, NOW, adapter_factory=factory)

    assert ran == [good.id]
    assert fresh(session, good.id).state == "Completed"
    untouched = fresh(session, bad.id)
    assert (untouched.state, untouched.requery_count) == ("Unknown", 0)
    assert untouched.next_requery_at == T0
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert any(str(bad.id) in message for message in errors)


# ---- notifications ---------------------------------------------------------------------
def test_on_outcome_is_called_after_the_commit_for_completed_or_failed_payments_only(
    session, session_factory, new_unknown, adapter_factory, biller, outcomes
):
    completed = new_unknown(since=T0 - minutes(2))
    failed = new_unknown(since=T0 - minutes(1))
    still = new_unknown()
    biller.answers[completed.reference] = success()
    biller.answers[failed.reference] = refused()
    seen_states = []

    def on_outcome(outcome):
        outcomes.append(outcome)
        with session_factory() as s:  # what a new session sees when the SMS goes out
            seen_states.append(s.get(Payment, outcome.payment_id).state)

    run_due_requeries(
        session_factory, NOW, adapter_factory=adapter_factory, on_outcome=on_outcome
    )

    assert [(o.reference, o.state) for o in outcomes] == [
        (completed.reference, "Completed"),
        (failed.reference, "Refunded"),
    ]
    assert seen_states == ["Completed", "Refunded"]
    assert still.reference not in [o.reference for o in outcomes]


def test_an_on_outcome_that_raises_changes_nothing_and_the_run_goes_on(
    session, session_factory, new_unknown, adapter_factory, biller
):
    first = new_unknown(since=T0 - minutes(1))
    second = new_unknown()
    biller.answers[first.reference] = success()
    biller.answers[second.reference] = success()

    def broken(outcome):
        raise RuntimeError("SMS provider down")

    ran = run_due_requeries(
        session_factory, NOW, adapter_factory=adapter_factory, on_outcome=broken
    )

    assert ran == [first.id, second.id]
    assert fresh(session, first.id).state == "Completed"
    assert fresh(session, second.id).state == "Completed"


def test_three_runs_use_the_three_tries_then_the_payment_is_left_for_reconciliation(
    session, session_factory, new_unknown, adapter_factory, biller
):
    payment = new_unknown()
    for at in (T0 + minutes(1), T0 + minutes(5), T0 + minutes(15), T0 + minutes(60)):
        run_due_requeries(session_factory, at, adapter_factory=adapter_factory)

    after = fresh(session, payment.id)
    assert biller.queried == [payment.reference] * 3
    assert (after.state, after.requery_count, after.next_requery_at) == ("Unknown", 3, None)
