# Chain of Responsibility: fraud checks

Module: `app/modules/fraud_checks` (Fraud Checks)
Main file: `app/modules/fraud_checks/rules/checks.py`

## 1. Problem

Before a payment is sent to a biller, PayLink must decide if it is allowed. There are four rules, and each one can say "no" for its own reason:

| Order | Rule | Rejects when |
|---|---|---|
| 1 | BlockedAccount | the account is Blocked and the block has not ended |
| 2 | SingleAmountLimit | the amount is below the minimum or above the maximum |
| 3 | DailyLimit | `paid_today + amount` is above the customer's daily limit |
| 4 | VelocityLimit | the customer already made `max_payments` payments inside the time window |

What makes this hard:

- The first rule that rejects must stop the check, and the customer must get that rule's reason.
- The numbers (limits, window, block time) must come from the `fraud_rules` table, so an admin can change them without a code change.
- A rule can be switched off (`is_active = false`), so the list of rules is not fixed.
- The check must be pure logic that is easy to test, with no database access inside it.

## 2. Code before

> Note: the original first version was not kept, so this is a reconstruction of the typical "before" shape: one function with all rules in `if` blocks.

```python
def check_payment(amount, daily_limit, paid_today, recent_times, now, status):
    if status == "Blocked":
        return "rejected: account is blocked"
    if amount < 10:
        return "rejected: amount is below the minimum"
    if amount > 5000:
        return "rejected: amount is above the maximum"
    if paid_today + amount > daily_limit:
        return "rejected: daily limit exceeded"
    recent = [t for t in recent_times if t > now - timedelta(seconds=60)]
    if len(recent) >= 5:
        return "rejected: too many payments"
    return "allowed"
```

Problems of this version: the numbers (10, 5000, 60, 5) are fixed in the code, a rule cannot be switched off, every new rule edits the same function, and each rule cannot be tested alone.

## 3. AI prompt

> Reconstructed prompt (the original text was not kept):

"PayLink must check every payment before it goes to the biller. The rules are: blocked account, single amount min/max, daily limit, and velocity (too many payments in a time window). The first rule that fails must reject the payment with its own reason. The numbers are stored in a `fraud_rules` table and each rule can be active or not. Use a design pattern, keep the checks pure (no database access), and write it in Python."

## 4. AI answer

> Reconstructed summary of the answer (the original text was not kept):

The AI suggested the **Chain of Responsibility** pattern:

- an abstract `FraudCheck` with `set_next` and `handle`;
- one subclass per rule, each with its own `_evaluate`;
- a function that reads the `fraud_rules` rows and links the active checks in a fixed order;
- a `PaymentContext` object that carries the data to the checks, so they never touch the database.

## 5. Critique (what was wrong, unnecessary or risky)

The design was good, but the first result still had problems that the final code or the audit fixed:

- **Wrong or risky**
  - *The block was never saved.* `VelocityCheck` returns `block_until`, but nothing wrote it to the database, so the customer could pay again after 60 seconds (audit finding). Fix: `FraudService.check_payment` now calls `apply_velocity_block` in the same session, without commit, so the pay flow commits the Rejected payment and the block together.
  - *The daily limit counted only Completed payments,* so payments still waiting for the biller were not counted. Fix: `get_paid_today` counts FundsHeld, SentToBiller, Unknown and Completed, and excludes the payment being checked (`exclude_payment_id`), because that payment already exists as Initiated.
  - *A velocity block looked like it never ends.* `BlockedAccountCheck` only reads `blocked_until`, which is the support-block column, while a velocity block fills `velocity_blocked_until`. Fix: `_effective_blocked_until` in `fraud_service.py` takes the later of the two dates.
  - *Missing or duplicated rule rows.* If a required rule is missing from `fraud_rules`, a chain built from the rest silently skips that rule. Fix: `build_chain` raises `FraudConfigurationError` for missing or duplicate rule types.
- **Unnecessary**
  - Putting numbers like 10 minutes or 6 payments in the code. They belong in `fraud_rules`.
  - Letting a check read the database. All reads happen in `FraudService` and the repository, so the checks stay pure.
- **Risky (known limitation)**
  - Two payments sent at the very same moment cannot see each other, so both can pass the daily limit. Closing this needs a lock in `pay_flow.py`.
  - A velocity block makes `get_current_user` refuse *every* request with 403 for the block time, not only payments.

## 6. Final code

File: `app/modules/fraud_checks/rules/checks.py`

**The handler base class.** Each check holds a link to the next one. `handle` asks `_evaluate`; a decision ends the chain, `None` passes the payment on, and the end of the chain means allowed.

```python
class FraudCheck(ABC):
    rule_type: str

    def __init__(self) -> None:
        self._next: FraudCheck | None = None

    def set_next(self, handler: "FraudCheck") -> "FraudCheck":
        self._next = handler
        return handler

    def handle(self, context: PaymentContext) -> FraudDecision:
        decision = self._evaluate(context)
        if decision is not None:
            return decision
        if self._next is not None:
            return self._next.handle(context)
        return ALLOWED

    @abstractmethod
    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        """Return a rejection, or None when this check passes."""
```

**A concrete handler** (the other three, `BlockedAccountCheck`, `SingleAmountCheck` and `VelocityCheck`, follow the same shape):

```python
class DailyLimitCheck(FraudCheck):
    rule_type = "DailyLimit"

    def __init__(self, rule_id: int) -> None:
        super().__init__()
        self._rule_id = rule_id

    def _evaluate(self, context: PaymentContext) -> FraudDecision | None:
        if context.paid_today + context.amount > context.daily_limit:
            return FraudDecision(
                rejected=True,
                reason="daily limit exceeded",
                rule_type=self.rule_type,
                rule_id=self._rule_id,
            )
        return None
```

**Building the chain from the database rules.** Only active rules are linked, in the fixed order `CHAIN_ORDER`:

```python
CHAIN_ORDER = ("BlockedAccount", "SingleAmountLimit", "DailyLimit", "VelocityLimit")

def build_chain(rules: Iterable[FraudRuleLike]) -> FraudCheck | None:
    ...  # validates missing and duplicate rule types first
    active = [rule for rule in all_rules if rule.is_active]
    checks = [_build_check(r) for r in active]  # raises for unknown types
    checks.sort(key=lambda check: CHAIN_ORDER.index(check.rule_type))
    for current, following in itertools.pairwise(checks):
        current.set_next(following)
    return checks[0] if checks else None

def run_fraud_checks(
    rules: Iterable[FraudRuleLike], context: PaymentContext
) -> FraudDecision:
    chain = build_chain(rules)
    return ALLOWED if chain is None else chain.handle(context)
```

**Who calls the chain.** `FraudService.check_payment` (`fraud_checks/services/fraud_service.py`) does the database reads, builds a `PaymentContext`, runs the chain, and saves a velocity block if the decision has `block_until`:

```python
decision = run_fraud_checks(rules, context)
if decision.block_until is not None:
    # Same session, no commit: the pay flow commits the Rejected
    # payment and the block together.
    apply_velocity_block(
        session,
        request.customer_id,
        decision.block_until,
        decision.reason or "velocity limit exceeded",
    )
return decision
```

### Why this fits Chain of Responsibility

- **Sender and handlers are separate.** `FraudService` only calls `run_fraud_checks`; it does not know how many checks exist.
- **First rejection wins.** A check either handles the payment (returns a decision with its own reason) or passes it on, so the customer sees exactly one clear reason.
- **Easy to change.** Adding a rule means one new subclass, one entry in `CHAIN_ORDER` and one `_build_check` branch. Switching a rule off is an `is_active` change in the database.
- **Order is on purpose.** The cheap account-status check runs first, and `VelocityCheck` is last because it is the only check whose decision also blocks the account.