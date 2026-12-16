"""Two scheduler runs re-querying the same payment at the same moment.

Real committed rows and separate connections (the `committed` fixture empties
every table around the test). The row lock in RequeryPaymentCommand.execute
must let only one run ask the biller and settle the hold; the other one then
sees a payment that is no longer Unknown (or no longer due) and skips it.
"""

from sqlalchemy.orm import Session, sessionmaker

from app.modules.payment_processing import Payment, run_due_requeries
from app.modules.payment_processing.tests.pay_flow.support import run_together
from app.modules.payment_processing.tests.requery.support import (
    StatusBiller,
    T0,
    history,
    ledger_count,
    make_unknown,
    minutes,
    success,
)
from app.modules.payment_processing.tests.test_payment_outcomes_concurrency import (
    committed_held_payment,
)

NOW = T0 + minutes(1)


def committed_unknown_payment(engine, ids):
    """A held payment, committed in Unknown since T0 (first re-query due at NOW)."""
    payment_id, _ = committed_held_payment(engine, ids, state="SentToBiller")
    with Session(engine, autoflush=False) as s:
        make_unknown(s, payment_id)
        s.commit()
    return payment_id


def test_two_runs_at_the_same_moment_query_and_settle_the_payment_once(engine, committed):
    payment_id = committed_unknown_payment(engine, committed)
    with Session(engine) as s:
        reference = s.get(Payment, payment_id).reference
    biller = StatusBiller(answers={reference: success()})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def one_run():
        return run_due_requeries(factory, NOW, adapter_factory=lambda key: biller)

    run_together([one_run, one_run])

    with Session(engine) as s:
        assert s.get(Payment, payment_id).state == "Completed"
        assert s.get(Payment, payment_id).requery_count == 1
        assert ledger_count(s, payment_id, "Charge") == 1
        assert [row for row in history(s, payment_id) if row[0] == "Completed"] == [
            ("Completed", "scheduler:requery")
        ]
    assert biller.queried == [reference]


def test_on_outcome_runs_only_after_the_payment_is_committed(engine, committed):
    payment_id = committed_unknown_payment(engine, committed)
    with Session(engine) as s:
        reference = s.get(Payment, payment_id).reference
    biller = StatusBiller(answers={reference: success()})
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    seen = []

    def on_outcome(outcome):
        with Session(engine) as other_connection:  # sees committed rows only
            seen.append(other_connection.get(Payment, outcome.payment_id).state)

    run_due_requeries(factory, NOW, adapter_factory=lambda key: biller, on_outcome=on_outcome)

    assert seen == ["Completed"]

