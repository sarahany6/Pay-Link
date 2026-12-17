"""sweep_stale_sent_to_biller: closes the known gap of pay_bill.

If the process dies between pay_bill's two transactions (or a TopUpNet callback
never comes), the payment stays in SentToBiller with its money held. Agreed rules:
  - Stale = state SentToBiller and it entered SentToBiller more than
    RULES.biller_timeout_seconds + RULES.stale_sent_margin_seconds before now
    (strictly more: exactly at the limit is not stale yet).
  - A stale payment moves to Unknown (trigger_source SWEEP_TRIGGER,
    "scheduler:stale-sweep") with its first next_requery_at = now + 1 minute
    (the schedule counts from when it became Unknown); requery_count stays 0
    and the money stays held. It is not failed and nobody is notified.
  - sweep_stale_sent_to_biller(session_factory, now) moves each payment in its
    own committed session and returns the ids it moved, oldest first.
"""

from datetime import timedelta

from app.config import RULES
from app.modules.payment_processing import (
    run_due_requeries,
    sweep_stale_sent_to_biller,
)
from app.modules.payment_processing.requery import SWEEP_TRIGGER
from app.modules.payment_processing.tests.requery.support import (
    HELD,
    T0,
    entered_state_at,
    fresh,
    held_for,
    history,
    make_unknown,
    minutes,
    success,
)

NOW = T0
LIMIT = timedelta(seconds=RULES.biller_timeout_seconds + RULES.stale_sent_margin_seconds)
SECOND = timedelta(seconds=1)


def sent_since(session, new_sent, at):
    payment = new_sent()
    entered_state_at(session, payment.id, "SentToBiller", at)
    return payment


def test_the_margin_is_in_the_configuration():
    assert isinstance(RULES.stale_sent_margin_seconds, int)
    assert RULES.stale_sent_margin_seconds > 0
    assert SWEEP_TRIGGER == "scheduler:stale-sweep"


def test_a_stale_sent_to_biller_payment_moves_to_unknown_with_its_first_requery_time(
    session, session_factory, wallet, new_sent
):
    payment = sent_since(session, new_sent, NOW - LIMIT - SECOND)

    moved = sweep_stale_sent_to_biller(session_factory, NOW)

    after = fresh(session, payment.id)
    assert moved == [payment.id]
    assert after.state == "Unknown"
    assert after.requery_count == 0
    assert after.next_requery_at == NOW + minutes(RULES.requery_delays_minutes[0])
    assert held_for(session, wallet.id, payment.id) == HELD  # never failed or refunded
    assert history(session, payment.id)[-1] == ("Unknown", SWEEP_TRIGGER)


def test_a_payment_not_older_than_the_limit_is_left_in_sent_to_biller(
    session, session_factory, new_sent
):
    at_limit = sent_since(session, new_sent, NOW - LIMIT)
    recent = sent_since(session, new_sent, NOW - SECOND)

    assert sweep_stale_sent_to_biller(session_factory, NOW) == []
    assert fresh(session, at_limit.id).state == "SentToBiller"
    assert fresh(session, recent.id).state == "SentToBiller"


def test_payments_in_other_states_are_left_alone(session, session_factory, new_sent):
    unknown = new_sent()
    entered_state_at(session, unknown.id, "SentToBiller", NOW - timedelta(hours=1))
    make_unknown(session, unknown.id, since=NOW - timedelta(minutes=59))
    rows = history(session, unknown.id)

    assert sweep_stale_sent_to_biller(session_factory, NOW) == []
    assert history(session, unknown.id) == rows


def test_every_stale_payment_is_moved_oldest_first(session, session_factory, new_sent):
    newer = sent_since(session, new_sent, NOW - LIMIT - SECOND)
    older = sent_since(session, new_sent, NOW - LIMIT - timedelta(minutes=10))

    assert sweep_stale_sent_to_biller(session_factory, NOW) == [older.id, newer.id]


def test_a_swept_payment_is_requeried_a_minute_later_and_completed(
    session, session_factory, new_sent, biller, adapter_factory, outcomes, record_outcome
):
    payment = sent_since(session, new_sent, NOW - LIMIT - SECOND)
    biller.answers[payment.reference] = success()

    sweep_stale_sent_to_biller(session_factory, NOW)
    run_due_requeries(
        session_factory, NOW + minutes(1), adapter_factory=adapter_factory,
        on_outcome=record_outcome,
    )

    assert fresh(session, payment.id).state == "Completed"
    assert [(o.reference, o.state) for o in outcomes] == [(payment.reference, "Completed")]
