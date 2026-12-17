# State pattern: the payment life cycle

**Where:** `app/modules/payment_processing/state/` (`base.py`: the state
interface; `states.py`: the eight concrete states and `state_for`), used by
`transition` in `app/modules/payment_processing/payment_service.py`.

## Problem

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

## Code before

The repository has no earlier version: the state machine was written
test-first (commit `c1f3775`, "add payment state machine, State pattern").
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

## Final code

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

## AI critique

_(to be written by Member 1)_
