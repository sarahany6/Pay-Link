# Command pattern: the re-query scheduler

**Where:** `app/modules/payment_processing/requery.py` (commands and invoker),
`app/scheduler.py` (the runner that calls the invoker).

## Problem

When a biller times out, PayLink cannot tell whether the bill was paid, so the
payment goes to **Unknown** and the customer's money stays **held**. The brief
says such a payment must be asked about again 1, 5 and 15 minutes after it
became Unknown, then left for nightly reconciliation, and never refunded
automatically. A second gap came from the pay flow itself: if the process
died between its two transactions, the payment stayed in **SentToBiller**
forever.

The work is many small, independent jobs ("ask about payment 42", "move
payment 57 to Unknown") that must be:

- run later, by a background loop, not by the request that created them;
- isolated: one failing job (an unknown biller key, a database error) must
  not stop or undo the others, so each needs its own transaction;
- safe to run twice at the same time (two loops, or a callback arriving
  during a re-query): the hold must be settled or released exactly once;
- testable without the loop, the clock or a real biller.

## Code before

`pay_flow.apply_biller_answer` already stored the first re-query time, but
nothing ever read it, and nothing looked at SentToBiller payments:

```python
if result.outcome == BillerOutcome.UNKNOWN:
    payment = transition(session, payment_id, "Unknown", trigger_source=trigger_source,
                         reason=result.reason)
    payment.next_requery_at = next_requery_at(datetime.now(UTC), payment.requery_count)
    session.flush()
    return payment
# ... and in the module docstring:
# "Nothing resolves such a payment yet ... until then this is a known gap."
```

Putting the work straight into a loop (`for p in due: query; if SUCCESS ...`)
would have mixed choosing payments, talking to the biller, the transaction
boundaries and the error handling into one function that can only be tested
by running the loop.

## Final code

Each job is a **command**: an object for one payment that stores what it
needs and does nothing until `execute(session)`. Both commands share one
interface, so one **invoker** runs either kind.

```python
class PaymentJob(Protocol):                       # the Command interface
    payment_id: int
    def execute(self, session: Session) -> object: ...

class RequeryPaymentCommand:                      # concrete command 1
    def __init__(self, payment_id, *, now, get_adapter=get_biller_adapter): ...
    def execute(self, session):
        payment = PaymentRepository(session).get_for_update(self.payment_id)  # row lock
        if payment is None or not self._is_due(payment):
            return None                           # settled or not due: skip
        result = _ask(adapter, payment.reference) # query_status; errors = no answer
        if result.outcome == BillerOutcome.SUCCESS:
            return _settled(session, complete_payment(...).payment, tries)
        if result.outcome == BillerOutcome.FAILED:
            return _settled(session, fail_payment(...), tries)
        payment.requery_count = tries             # still Unknown, money still held
        payment.next_requery_at = next_requery_at(unknown_since, tries)  # None after 3rd

class MarkStaleUnknownCommand:                    # concrete command 2
    def execute(self, session) -> bool: ...       # SentToBiller -> Unknown, first time

def _run_each(session_factory, jobs, name):       # the invoker
    for job in jobs:
        try:
            with session_factory() as session:    # one transaction per job
                result = job.execute(session)
                session.commit()
        except Exception:
            logger.exception(...)                 # logged, rolled back, others go on
            continue
        done.append((job.payment_id, result))
```

The clients only choose payments and build commands:

```python
def run_due_requeries(session_factory, now, *, adapter_factory, on_outcome):
    jobs = (RequeryPaymentCommand(pid, now=now, get_adapter=adapter_factory)
            for pid in due_requery_ids(session, now))
    for _, outcome in _run_each(session_factory, jobs, "re-query"):
        if outcome is not None:
            notify_safely(on_outcome, outcome)    # SMS only after the commit
```

`app/scheduler.py` calls `sweep_stale_sent_to_biller` and `run_due_requeries`
every 30 seconds (and the nightly reconciliation once a day) from a background
task started in FastAPI's lifespan; it never talks to a biller itself.

### Roles

| Command pattern role | PayLink                                                     |
|----------------------|-------------------------------------------------------------|
| Command (interface)  | `PaymentJob` (`execute(session)`)                           |
| Concrete commands    | `RequeryPaymentCommand`, `MarkStaleUnknownCommand`           |
| Receiver             | `complete_payment` / `fail_payment` / `transition`, the biller adapter |
| Invoker              | `_run_each` (one transaction per command)                   |
| Client               | `run_due_requeries`, `sweep_stale_sent_to_biller`, `Scheduler.tick` |

### What it bought us

- **Isolation:** the invoker gives every command its own transaction, so a
  failing job is rolled back and logged and the next one still runs.
- **Safe repeats:** `execute` locks the row and re-checks the state and the
  due time after the lock, so two runners (or a callback during a re-query)
  settle a hold once; this is tested with real concurrent sessions.
- **Testability:** a command is tested by calling `execute` with a fake
  biller and a fixed `now`; the invoker and the loop are tested separately.
- **Open for new jobs:** a new kind of background job is a new class with
  `execute`; the invoker and the runner do not change.

## AI critique

_(to be written by Member 1)_
