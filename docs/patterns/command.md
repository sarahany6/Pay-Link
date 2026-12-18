# Command pattern: the re-query scheduler

**Where:** `app/modules/payment_processing/requery.py` (commands and invoker),
`app/scheduler.py` (the runner that calls the invoker).

## 1. Problem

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

## 2. Code before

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

## 3. AI refactoring prompt

The task prompt (sent at the start of the work, on branch
`requery-scheduler`). Phase 3 of this prompt ("cleanup/refactor") is the step
that produced the refactoring.

```text
I'm Member 1 (Payment core) on the PayLink team project (FastAPI + PostgreSQL, modular monolith). Phase 2 is due Fri 18 Dec, and Member 4 (Reem) is waiting on my work, so keep the scope tight.

Repo on my laptop: D:\Rahma\0Important\Uni\3.1\Adv. SWE\A1 (you have write access through the connected folder). I'm on the new branch requery-scheduler, made from reconciliation-routes. Read the existing code before writing anything: payment_processing/ (pay_flow.py, payment_outcomes.py, repository.py, retry_schedule.py, routes/dependencies.py), biller_integration/ (BillerAdapter.query_status, get_adapter), reconciliation/nightly.py, app/main.py, app/config/business_rules.py.

TASK: the Re-query scheduler with the Command pattern (graded as a design pattern).
1. A RequeryPaymentCommand (one job = one Unknown payment) with execute(). It locks the payment (get_for_update), skips it if it is no longer Unknown, calls the biller's query_status, then:
   - SUCCESS → complete_payment
   - FAILED → fail_payment
   - still unknown, timeout or BillerUnavailableError → requery_count + 1, next_requery_at = next_requery_at(...), which is None after the 3rd try. Then the payment waits for reconciliation. NEVER fail or refund it automatically.
   Every state change goes through the existing payment_outcomes functions, with a trigger_source like "scheduler:requery".
2. A query for the due jobs: Unknown payments with next_requery_at <= now. Each command runs in its own session/transaction, so one failure doesn't stop the others.
3. A stale SentToBiller sweep: a payment stuck in SentToBiller longer than biller_timeout_seconds plus a margin (put the margin in config) moves to Unknown with its first next_requery_at. This closes the known gap from pay_flow.
4. The runner: a simple in-process background loop started in FastAPI's lifespan in app/main.py. Every N seconds (config) it runs the sweep and then the due re-query commands. Once a night (time in config, Cairo time) it calls run_nightly_reconciliation(SessionLocal, yesterday). It must be easy to switch off in tests (config flag or env var). The logic must be testable without the loop: tests call a plain function like run_due_requeries(session_factory, now, adapter_factory, on_outcome) directly.
5. Notifications: when a re-query completes or fails a payment, call on_outcome (get_on_outcome from routes/dependencies) so the customer gets the SMS/push. Also fix the same gap in Reconciliation: reconcile currently completes or fails Unknown payments without notifying. Suggest the smallest way to do both (for example an optional on_outcome argument) and ask me before changing reconcile's signature.

Rules from the brief: re-queries at 1, 5 and 15 minutes (RULES.requery_delays_minutes), counted from when the payment became Unknown. After 3 tries, wait for reconciliation. Unknown is never refunded automatically. Money stays held while Unknown. A row lock so two events never settle or release one hold twice. All values in config, all money Decimal.

HOW TO WORK (strict TDD, because the commit history is graded):
- Phase 1: write ONLY the failing tests (command outcomes, max 3 tries, skipped if already settled, sweep, one bad job doesn't stop the others, notifications called), then STOP and wait for me to say "go".
- Phase 2: write code until green, then stop.
- Phase 3: cleanup/refactor, then stop.
- After each phase, list every assumption you made (I must explain every line at my individual discussion).
- I run ALL the tests myself, including the database tests. Do NOT run pytest, flake8 or any test yourself. Give me the command with short output, flake8 first:
  flake8 app tests ; pytest app/modules/payment_processing app/modules/reconciliation -q -x --tb=line
- After each phase, give me the git commands. Every commit has a second message line: git commit -m "<message>" -m "AI: Claude"
  Commit order: test(...) failing tests → feat(...) code → refactor(...) cleanup.
- Don't commit the PDF report, the docs/design PNGs or docs/design/Final/.
- Go one step at a time. Ask at most 3 open questions before Phase 1, each with your suggested default.
- At the end, write a short draft of the Command pattern note (problem, code before, final code) for docs/patterns/command.md. I'll add my AI-critique part myself.
```

## 4. AI answer (summary)

(reconstructed from the commit history)

The AI worked test-first in three commits:

1. `7a8da90`: failing tests for the re-query command, the due jobs, the
   stale sweep, the runner and the reconciliation notifications.
2. `b37fc0f`: the first code.
   - `RequeryPaymentCommand.execute` locks the payment, skips it if it is no
     longer Unknown or not due, asks the biller, and then completes it, fails
     it, or leaves it Unknown with the next re-query time.
   - `run_due_requeries` runs one command per due payment, each in its own
     session.
   - `sweep_stale_sent_to_biller` moves stuck SentToBiller payments to
     Unknown. It is a plain function with a helper `_mark_unknown`, not a
     command.
   - `app/scheduler.py` runs the sweep and the re-queries every 30 seconds,
     and the nightly reconciliation at 02:00 Cairo time.
   - New settings in config: `stale_sent_margin_seconds`,
     `scheduler_interval_seconds`, `nightly_reconciliation_time`. Tests switch
     the scheduler off with `PAYLINK_SCHEDULER_ENABLED=0`.
3. `3617502`: the cleanup (Phase 3), which fixed the points in section 5.

In `b37fc0f` the sweep had its own copy of the invoker loop:

```python
moved = []
for payment_id in stale:
    try:
        with session_factory() as session:
            _mark_unknown(session, payment_id, now, STALE_REASON.format(limit))
            session.commit()
    except InvalidTransition:  # a callback or the pay flow answered first
        continue
    except Exception:
        logger.exception("stale sweep of payment %s failed; it is rolled back", payment_id)
        continue
    moved.append(payment_id)
return moved
```

## 5. Critique

The problems below are in the first answer (`b37fc0f`). The AI fixed them in
its own cleanup step (`3617502`). Afterwards, I compared the two commits with
the AI's help to write this critique. No test failed because of them: they
are design problems, not wrong behaviour.
(reconstructed from the commit history)

### What was wrong

- **The Command pattern was only half applied.** Only the re-query was a
  command. The stale sweep was a plain function (`_mark_unknown`), and there
  was no shared Command interface. My prompt named only one command, and the
  AI followed it literally. The cleanup added the `PaymentJob` interface and
  `MarkStaleUnknownCommand`, so both jobs now have the same `execute(session)`.
- **Old comments stayed after the code changed.** After the sweep closed the
  gap, `pay_flow.py` still said "until then this is a known gap" and "They are
  not exported from the package". The cleanup rewrote both comments.

### What was unnecessary

- **Two invokers.** `run_due_requeries` and `sweep_stale_sent_to_biller` each
  had their own copy of the same loop (`for` … `with session_factory()` …
  `commit` … `except Exception`), shown in section 4. The cleanup replaced
  both with one invoker, `_run_each`.
- **The same helper written twice.** `requery.py` had `_failure_reason`, which
  did the same thing as `_reason` in `pay_flow.py`. The cleanup kept one
  shared function, `status_reason_or`.

### What was risky

- **Reconciliation imported Payment's routes:**
  `from app.modules.payment_processing.routes.dependencies import get_on_outcome`.
  This breaks the module rule (use another module only through its
  `__init__.py`). If that routes file moved, Reconciliation would break. My
  prompt pointed the AI to `routes/dependencies`, which led to this.
- **Two notifiers that were the same only because of a cache.** `app/main.py`
  called `get_on_outcome()` in two places. Without the cache, the scheduler and
  the routes would get different notifiers. The cleanup builds the notifier
  once (`app.state.on_outcome = get_on_outcome()`), and every part reads it
  from there.

## 6. Final code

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
    done = []
    for job in jobs:
        try:
            with session_factory() as session:    # one transaction per job
                result = job.execute(session)
                session.commit()
        except Exception:
            logger.exception(...)                 # logged, rolled back, others go on
            continue
        done.append((job.payment_id, result))
    return done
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

## Pattern to folder map

| Pattern | Folder |
|---|---|
| Command | `app/modules/payment_processing/requery.py` (commands and invoker), `app/scheduler.py` (runner) |
