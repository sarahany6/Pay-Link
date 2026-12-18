# State pattern: the payment life cycle

**Where:** `app/modules/payment_processing/state/` (`base.py`: the state
interface; `states.py`: the eight concrete states and `state_for`), used by
`transition` in `app/modules/payment_processing/payment_service.py`.

## 1. Problem

A payment moves through eight states (Brief, section 2.5):

```
Initiated -> FundsHeld -> SentToBiller -> Completed
    |                          |   \
    v                          |    -> Unknown -> Completed | Failed
 Rejected                      v
                             Failed -> Refunded
```

Only these moves are legal. Completed, Rejected and Refunded are final. Many
places ask for a move: the pay-a-bill flow, the TopUpNet callbacks, the
re-query scheduler, reconciliation. Some of them can ask at the same time and
for the same payment, for example a late callback that arrives during a
re-query. An illegal move must never be written. If it were, a hold could be
settled twice, or a Completed payment could become Failed and refund money
the biller already has.

The rules had to be:

- in **one place**, so every caller gets the same answer;
- easy to read against the brief's diagram, one state at a time;
- easy to extend when a state is added, without editing a long condition;
- testable without a database.

## 2. Code before

The repository has no earlier version: the state code was written after the
first two tests (`d94c56f`) and committed in `c1f3775` ("add payment state
machine, State pattern").
Without the pattern, the same rules would be one conditional, copied or
imported by every caller:

```python
# Illustration of the design we did not choose.
def can_move(current: str, target: str) -> bool:
    if current == "Initiated":
        return target in ("FundsHeld", "Rejected")
    elif current == "FundsHeld":
        return target == "SentToBiller"
    elif current == "SentToBiller":
        return target in ("Completed", "Failed", "Unknown")
    elif current == "Unknown":
        return target in ("Completed", "Failed")
    elif current == "Failed":
        return target == "Refunded"
    return False          # Completed, Rejected, Refunded ... and any typo
```

Every new rule (a new state, or a state that must also check something)
means editing this one function. A misspelled state name silently returns
False instead of failing. Nothing stops a caller from writing
`payment.state = "Completed"` directly and skipping the check.

## 3. AI refactoring prompt

The state work was done in three AI tasks. The prompts below are shortened
to the parts that matter for the state machine; `[...]` marks a cut. The
words are the original ones.

### 3.1 The state machine (10 Dec)

Sent after the first two tests (`d94c56f`) and before the code (`c1f3775`).

```text
I am building the payment life cycle using the State design pattern. A payment is
always in exactly one of 8 states. Only these transitions are allowed:
Initiated    -> FundsHeld, Rejected
FundsHeld    -> SentToBiller
SentToBiller -> Completed, Failed, Unknown
Unknown      -> Completed, Failed
Failed       -> Refunded
Completed, Rejected, Refunded are final (no transitions out).
Any other move must raise an error.
[...]
Write the code that makes these tests pass, using the State pattern: an abstract
base class, one small class per state, each knowing which states it may move to.
CONSTRAINTS
- Put the code in app/modules/payment_processing/state/ and export
  InvalidTransition and state_for from state/__init__.py.
[...]
- State objects must not change after creation; transition_to returns the next
  state object instead of changing itself.
- state_for must raise ValueError for an unknown state name.
- Do not add features I did not ask for (no database models, no logging, no events).
[...]
3. Then tell me what you are unsure about or what could be risky.
```

### 3.2 `transition()` (13-14 Dec)

Its step (3), "a cleanup pass", is the step that produced the refactoring in
`c0b2416`. (reconstructed from the commit history)

```text
Task: add the persistence and core service layer.
1. payment_processing/repository.py: class PaymentRepository(session) with [...]
get_for_update(payment_id) (SELECT ... FOR UPDATE).
2. payment_processing/payment_service.py: create_payment(...) -> (payment, created).
[...] and writes the first PaymentStateChange (from_state NULL, to_state Initiated).
transition(session, payment_id, target_state, *, trigger_source, reason=None) locks
the row, validates with state_for(current).transition_to(target), updates
payments.state, writes a PaymentStateChange row, and raises InvalidTransition for
any move not allowed.
[...]
Tests required (real Postgres via the existing fixtures): [...] every allowed
transition writes one history row; a forbidden transition raises InvalidTransition
and writes nothing; two sessions transitioning the same payment at the same moment
end with exactly one history row for that move; [...]
Order of work: (1) write the tests only [...] then STOP and wait for me. (2) After I
say "go", write the code until they pass. (3) Then a cleanup pass with the tests
still green.
```

### 3.3 Payment outcomes (15 Dec)

Its Phase 3 ("cleanup") is the step that produced the refactoring in
`a3c5ed7`.

```text
1. complete_payment(session, payment_id, *, trigger_source, ...) : SentToBiller or
Unknown -> Completed. [...]
2. fail_payment(session, payment_id, *, trigger_source, reason): SentToBiller or
Unknown -> Failed, release the hold once, then Failed -> Refunded. [...]
3. Rejection fields: extend transition() with optional keyword arguments
rejected_by_fraud_rule_id and status_reason, set in the SAME step as the Rejected
move [...]
RULES:
- Lock the payment row first (get_for_update). Duplicate or late events must be
safe: the first event wins and the second changes nothing and writes nothing.
- Every state change writes exactly one history row.
[...]
1. Phase 1: write the tests only, run them, show me they fail for the right reason,
then STOP and wait for me to say "go".
2. Phase 2: write the code until they pass.
3. Phase 3: cleanup.
```

## 4. AI answer (summary)

### 4.1 The state machine (10 Dec)

From the AI's answer:

- `base.py`: `InvalidTransition`, and the abstract class `PaymentState` with
  `allowed_next()` (abstract) and `transition_to()` (the shared code).
  `__slots__ = ()` so a state object cannot be changed.
- `states.py`: one class for each of the 8 states, a lookup dictionary
  `_STATES_BY_NAME`, and `state_for(name)`, which raises `ValueError` for an
  unknown name.
- `state/__init__.py`: `__all__ = ["InvalidTransition", "PaymentState", "state_for"]`.
- The AI listed five doubts: the tests must run from the project root (import
  path); `transition_to("Bogus")` raises `InvalidTransition`, not `ValueError`,
  and it asked us to confirm this; two state objects are never `==`, so names
  must be compared; `allowed_next()` names classes that are defined further
  down the file; and it did not run the tests.

We committed it in `c1f3775` with one change: the AI's relative imports
(`from .base import PaymentState`) became full paths
(`from app.modules.payment_processing.state.base import PaymentState`), to
match the rest of `app/`.

### 4.2 `transition()` (13-14 Dec)

(reconstructed from the commit history)

1. `b03fb98`: failing tests for `PaymentRepository`, `create_payment` and
   `transition`, including real concurrent sessions.
2. `39f1e64`: the code. `transition` locks the row (`get_for_update`), asks
   `state_for(current).transition_to(target_state)`, sets the new name and
   writes one history row. `create_payment` writes the first history row
   (`from_state` NULL, `Initiated`).
3. `c0b2416`: the cleanup, "single helper for writing state-change rows".

In `39f1e64` each of the two functions built the history row itself.
This is the copy in `create_payment`:

```python
if created:
    session.add(
        PaymentStateChange(
            payment_id=payment.id,
            from_state=None,
            to_state=INITIAL_STATE,
            changed_at=now,
            trigger_source=_creation_source(customer_id, agent_id),
            reason=None,
        )
    )
    session.flush()
```

### 4.3 Payment outcomes (15 Dec)

(reconstructed from the commit history)

1. `afb9f7e`: failing tests for the outcomes and the rejection fields.
2. `80f266c`: `complete_payment` and `fail_payment` in `payment_outcomes.py`;
   `transition()` gets `rejected_by_fraud_rule_id` and `status_reason`.
3. `a3c5ed7`: the cleanup, "state names from the state classes, tidy
   outcome helpers".

In `80f266c` the state names were typed again as strings:

```python
# payment_outcomes.py
COMPLETED = "Completed"
FAILED = "Failed"
REFUNDED = "Refunded"

# payment_service.py
REJECTED = "Rejected"
STATES_WITH_STATUS_REASON = (REJECTED, "Failed")
...
if rejected_by_fraud_rule_id is not None and target_state != REJECTED:
```

## 5. Critique

The points come from two places: the AI's own answer of 10 Dec, and a
comparison of the first code commits with their cleanup commits
(`39f1e64` -> `c0b2416`, `80f266c` -> `a3c5ed7`).

### What was wrong

- **It did not follow the project's import style.** The AI used relative
  imports (`from .base import PaymentState`), but the rest of `app/` uses full
  paths. The code worked, so this is not a bug. My prompt did not say which
  style the project uses, so the AI could not know it. I changed the imports
  before committing (`c1f3775`), to match the rest of `app/`.
- **The AI's commit message did not describe the commit.** The AI wrote the
  message of `50cc21c`: "refactor: fix flake8 line-ending warning in payment
  state tests". The commit does add the missing newline at the end of the
  file, but it also adds 57 lines of tests: all 9 allowed moves, every
  forbidden move, unknown names and unchangeable state objects. Someone who
  reads `git log` cannot see where these tests were added. The commit is
  already on main, so we explain it here instead of changing the history.
  (reconstructed from the commit history)

### What was unnecessary

- **An export nobody asked for.** The prompt asked to export
  `InvalidTransition` and `state_for`. The AI also exported `PaymentState`.
  No code outside the `state` package imports it. It is harmless, so we kept
  it.
- **The same history-row code written twice** (`39f1e64`). `create_payment`
  and `transition` each built the `PaymentStateChange` row and flushed it
  (section 4.2). With two copies, a later change could be made in one place
  only, and the two kinds of history rows would then differ. The cleanup
  (`c0b2416`) moved it into one helper, `_write_state_change`.
  (reconstructed from the commit history)
- **A return value nobody used** (`80f266c`). `require_status_reason(value) -> str`
  ended with `return value`, but both callers ignore the result. The cleanup
  (`a3c5ed7`) changed it to `-> None` and removed the `return`.
  (reconstructed from the commit history)

### What was risky

- **State names typed by hand again** (`80f266c`, section 4.3). The state
  classes already had these names (`Completed.name`), and this is the typo risk
  that section 2 warns about. A typo passed to `transition()` fails loudly
  (`InvalidTransition`). A typo in a comparison (`!= REJECTED`, or the
  `"Failed"` in `STATES_WITH_STATUS_REASON`) fails silently: the check just
  gives the wrong answer. The cleanup (`a3c5ed7`) uses `Completed.name`,
  `Rejected.name` and so on. (reconstructed from the commit history)
- **State objects are never equal** (the AI said this itself).
  `Initiated() == Initiated()` is `False`, because the class defines no
  equality. Code that compared state objects would silently get the wrong
  answer. We kept the design and compare names: `transition` stores
  `next_state.name`, and the tests check `.name`.
- **One error for two different mistakes** (the AI asked us to decide).
  `transition_to("Bogus")` raises `InvalidTransition`, the same error as an
  illegal move, while `state_for("Bogus")` raises `ValueError`. We accepted
  this. The test `test_transition_to_unknown_name_raises_invalid_transition`
  (`50cc21c`) fixes the behaviour, so it cannot change by accident.

## 6. Final code

Each state is a small class that knows its own name and which states may
come next. The base class holds the one shared behaviour: moving.

```python
class PaymentState(ABC):                              # the State interface
    __slots__ = ()                                    # no data: cannot be changed
    name: ClassVar[str]

    @abstractmethod
    def allowed_next(self) -> tuple[type["PaymentState"], ...]: ...

    def transition_to(self, target_name: str) -> "PaymentState":
        for next_class in self.allowed_next():
            if next_class.name == target_name:
                return next_class()
        raise InvalidTransition(f"Cannot move from {self.name} to {target_name}")


class SentToBiller(PaymentState):                     # a concrete state
    __slots__ = ()
    name = "SentToBiller"

    def allowed_next(self):
        return (Completed, Failed, Unknown)


class Completed(PaymentState):                        # a final state
    __slots__ = ()
    name = "Completed"

    def allowed_next(self):
        return ()


def state_for(name: str) -> PaymentState:             # stored name -> state object
    state_class = _STATES_BY_NAME.get(name)
    if state_class is None:
        raise ValueError(f"Unknown payment state: {name!r}")
    return state_class()
```

The context is the payment row. Its state is stored as a name (`payments.state`),
and the only code that changes it is `transition`:

```python
def transition(session, payment_id, target_state, *, trigger_source, reason=None, ...):
    payment = PaymentRepository(session).get_for_update(payment_id)   # row lock
    if payment is None:
        raise PaymentNotFound(...)
    current = payment.state
    next_state = state_for(current).transition_to(target_state)       # may raise
    payment.state = next_state.name
    _write_state_change(session, from_state=current, to_state=next_state.name, ...)
    return payment
```

`complete_payment`, `fail_payment`, the pay flow, the callbacks, the
re-query commands and reconciliation all go through `transition`. A late or
duplicate outcome (for example a callback for a payment the re-query already
completed) raises `InvalidTransition` and writes nothing.

### Roles

| State pattern role | PayLink                                                        |
|--------------------|----------------------------------------------------------------|
| Context            | the `Payment` row, changed only through `transition`            |
| State (interface)  | `PaymentState` (`allowed_next`, `transition_to`)                |
| Concrete states    | `Initiated`, `FundsHeld`, `SentToBiller`, `Unknown`, `Completed`, `Failed`, `Rejected`, `Refunded` |
| State factory      | `state_for(name)`: the stored name back to its state object     |

### What it bought us

- **One source of truth:** every caller asks the same objects, so the
  life cycle cannot differ between the pay flow, the callbacks, the scheduler
  and reconciliation.
- **Readable against the brief:** each class reads like one box of the
  diagram with its arrows.
- **Fails loudly:** an unknown name raises `ValueError` and an illegal move
  raises `InvalidTransition`, so nothing is written silently.
- **Safe under concurrency:** `transition` locks the row before it asks the
  state, so two requests for the same payment run one after the other, and
  the second one sees the new state and is refused. This is tested with real
  concurrent sessions.
- **Every move is recorded:** `transition` writes the `payment_state_changes`
  history row in the same flush as the new state.
- **Testable without a database:** the state classes are plain objects.

## Pattern to folder map

| Pattern | Folder |
|---|---|
| State | `app/modules/payment_processing/state/` (`base.py`, `states.py`); used by `transition` in `app/modules/payment_processing/payment_service.py` |
