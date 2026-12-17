# Strategy pattern: service fees

**Where:** `app/modules/fees_commissions/strategies/fee_strategies.py` (the
strategies, `strategy_for` and `calculate_fee`), used by `quote_fee` in
`app/modules/fees_commissions/fee_service.py`. An admin edits a rule with
`update_fee_rule` (`app/modules/fees_commissions/fee_rule_admin.py`), through
`PUT /admin/fee-rules/{id}`.

## 1. Problem

Each biller service charges a fee calculated in a different way (Brief,
business rules):

- **Fixed:** electricity and water pay 2.50 EGP for any amount;
- **Percentage:** a mobile top-up pays 1.5% of the amount, never less than
  1.00 EGP;
- **Tiered:** internet pays 2.00 EGP up to and including 200.00, and 4.00 above;
- **Promotion:** during a rule's promotion dates the fee is 0.00, whatever
  the type.

The brief also says an admin must be able to **edit fees without
redeploying** (FR-24 / US-24). That includes switching a service to another
kind of fee, and new fee kinds may come later. The calculation must stay
exact (Decimal, rounded half-up to 2 places). It must also be testable
without a database.

## 2. Code before

The fee algorithm was never one big conditional in the repository: the
strategies arrived together with the Fees and Commissions module. Without
the pattern, the fee would be one function that branches on the type:

```python
# Illustration of the design we did not choose.
def calculate_fee(rule, amount, today):
    if rule.promotion_start and rule.promotion_start <= today <= rule.promotion_end:
        return Decimal("0.00")
    if rule.fee_type == "Fixed":
        return to_money(rule.fixed_amount)
    elif rule.fee_type == "Percentage":
        return max(to_money(amount * rule.percentage / 100), to_money(rule.minimum_fee or 0))
    elif rule.fee_type == "Tiered":
        return to_money(rule.low_tier_fee if amount <= rule.tier_threshold
                        else rule.high_tier_fee)
    raise ValueError(rule.fee_type)
```

The edit part did have a real "before". Until the admin routes, the fee
values lived only in `app/config/business_rules.py` (for example
`electricity_water_fee = Decimal("2.50")`) and were copied into `fee_rules`
by the seed. Changing a fee meant changing code or the database by hand:
there was no supported way to do it while the system runs.

Our own first version, the `FeeCalculator` (`0ab0645`), already used
strategies, so it is not a "before". It is the AI answer in section 4.1.

## 3. AI refactoring prompt

The fee work was done in four AI tasks. The prompts below are shortened to
the parts that matter for the fees; `[...]` marks a cut. The words are the
original ones.

### 3.1 The FeeCalculator (10 Dec)

This chat had no access to the repository. I had not noticed that Malak
(Member 2) had already written the fee strategies (`d62ca58`, merged into
main on 10 Dec), and the prompt does not mention them. Its step 4 ("one
real cleanup") produced the refactoring in `ec30d54` and `0ab0645`.

```text
Context: I am Member 1 (payment core) on PayLink, a bill-payment backend
( FastAPI, PostgreSQL, pytest, flake8). My branch is payment-core.
Done so far: the payment state machine (State pattern) and idempotency.
Now I am building the fee strategies in
app/modules/fees_commissions/strategies/.

Task: Build the fee calculation with the Strategy pattern, using TDD.
Fee rules:
- Electricity and water: fixed 2.50 EGP.
- Mobile top-up: 1.5% of the amount, minimum 1 EGP.
- Internet: 2 EGP up to and including 200 EGP, 4 EGP above 200.
- Promotion: fee is 0 for one chosen biller between two configurable dates.
[...]
Constraints:
- All money uses Decimal, never float. Round to 2 decimals.
- Rule values (2.50, 1.5%, 200, 4, dates) come from config, not hard-coded
  in the strategy classes.
[...]
- No extra classes or layers I did not ask for.
[...]
Work in small steps. Wait for me after each step:
1. List the test cases first [...]
2. Write the failing tests only. I will run them and commit them.
3. Write the smallest code that passes. I will commit it.
4. Suggest one real cleanup. I will commit it.
5. Tell me what the AI got wrong or what you assumed [...]
```

After the AI's list of test cases, I asked for three changes:

```text
1. Tests 12 to 15: "any biller" is too vague. Name one biller, for example
   topupnet. [...]
2. Test 18: it only proves the fixed fee comes from config. Add one more for
   the tier limit [...]
3. Add one test: an unknown service type gives a clear error. Without it, a
   typo could give a wrong fee silently.
```

### 3.2 Removing the duplicate (13 Dec)

The prompt was not kept. The commit bodies of `72bcbd7` and `95a109e` say
the work was done with help from Claude.
(reconstructed from the commit history)

### 3.3 `quote_fee` (15 Dec)

This prompt names Malak's code on main and says not to duplicate it. Its
step (3), "a cleanup pass", produced the refactoring in `2c9ffd6`.

```text
Context: [...] I am Member 1, owner of fees_commissions. [...] Already on
main, do not rewrite or duplicate:
app/modules/fees_commissions/strategies/fee_strategies.py
(calculate_fee(rule, amount, today), strategy_for, is_promotion_active),
commission_calculator.py (calculate_commission(fee)), [...] Before writing
anything, read those files [...]

Task: add the service layer of the Fees and Commissions module.
[...]
2. fees_commissions/fee_service.py: a frozen dataclass FeeQuote(fee: Decimal,
commission: Decimal, promotion_applied: bool) and quote_fee(session, *,
fee_rule_id, bill_amount, today, has_agent=False) -> FeeQuote. It loads the
FeeRule by id (raise FeeRuleNotFound if missing), calls the existing
calculate_fee, and calls the existing calculate_commission only when
has_agent is true. [...] Reuse the existing functions; do not re-implement
any calculation.
[...]
4. Tests [...]: [...] a rule changed in the database between two calls
changes the second quote (no caching).
[...]
Order of work: (1) write the tests only, [...] and STOP. (2) After I paste
the failing output and say "go", write the code. (3) After I paste the
passing output, do a cleanup pass.
```

### 3.4 The admin edit of fee rules (17 Dec)

Its Phase 3 ("cleanup/refactor") produced `4b647de`. Its last line also
asked for the first draft of this note (sections 1, 2 and 6, commit
`8688372`).

```text
I'm Member 1 (Payment core) on the PayLink team project (FastAPI + PostgreSQL,
modular monolith). [...] keep the scope SMALL: a minimal, well-tested admin
slice, not a full admin system.
[...]
TASK: Admin and Biller Catalog (brief: "Add, edit and disable billers and
services with required fields. Edit fees and limits without redeploying. [...]
Admin actions are audited.")
Admin-only routes under /admin:
[...]
3. Fee rules: edit a service's fee rule (type, values, promotion dates),
validated the same way the fee strategies expect. Show that the next quote_fee
uses the new value with no restart.
[...]
7. Every write above records an audit record through accounts_wallet's
record_audit (who = the admin, why = a short reason). Read its signature first.
Respect the module rule: other modules only through their package's public
interface (__init__.py exports). No migrations unless truly needed (ask first).
All money Decimal.
[...]
HOW TO WORK (strict TDD, because the commit history is graded):
- Phase 1: write ONLY the failing tests, then STOP and wait for me to say "go".
- Phase 2: write code until green, then stop.
- Phase 3: cleanup/refactor, then stop.
[...]
- At the end, draft docs/patterns/state.md and docs/patterns/strategy.md
(problem, code before, final code, pointing to payment_processing/state/ and
fees_commissions/strategies/). I'll add my AI-critique part myself.
```

## 4. AI answer (summary)

### 4.1 The FeeCalculator (10 Dec)

From the AI's answer:

- Step 1: a list of 18 test cases and four assumptions: rounding is half
  up, both promotion days are included, the promotion belongs to a biller,
  and today's date is an input. It asked whether the promotion belongs to a
  biller or to one service; I accepted "biller".
- Steps 2 and 3: the tests build a plain config dict themselves. The code is
  `FeeCalculator(config)` in `fee_calculator.py`, three strategy classes in
  `strategies/` (`fixed.py`, `percentage.py`, `tiered.py`) and its own
  rounding helper `strategies/money.py`. The AI explained: "The calculator
  reads the config once."
- It warned that a wrong fee type in the config gives a plain `KeyError`,
  and that no test covers it. Step 4 fixed this with a clear `ValueError`.
- Step 5: a list of what it got wrong. It also said that the calculator
  "does not yet read the real config file or the database".

Commits: `72e286b` (failing tests), `a3a3bdd` (code), `ec30d54` (failing
test for an unknown fee type), `0ab0645` (the cleanup).

The first code (`a3a3bdd`):

```python
class FeeCalculator:
    def __init__(self, config):
        self.strategies = {}
        for service_type, settings in config["fees"].items():
            strategy_class = STRATEGY_TYPES[settings["type"]]  # KeyError on a typo
            self.strategies[service_type] = strategy_class(settings)
        self.promotion = config.get("promotion")
```

### 4.2 Removing the duplicate (13 Dec)

(reconstructed from the commit history)

1. `b3f514d`: two tests for Malak's `calculate_fee`, checking that the fixed
   fee and the tier threshold come from the rule, not from the code.
2. `72bcbd7`: `fee_calculator.py` and its tests removed.
3. `95a109e`: `strategies/fixed.py`, `percentage.py`, `tiered.py` and
   `money.py` removed. Malak's `fee_strategies.py` and `app/shared/money.py`
   stay.

### 4.3 `quote_fee` (15 Dec)

From the AI's answer:

- Tests: 11 test functions (14 cases). At that time the conftest created
  only the `fee_rules` table, so the module did not import other modules
  (a later step, `fe927dc`, changed this for the commissions tests). The
  no-caching test changes the rule with plain SQL, the way an admin would.
- Code: `session.get(FeeRule, fee_rule_id, populate_existing=True)`, so the
  rule is read again on every call; then the existing `calculate_fee`,
  `calculate_commission` (only with an agent) and `is_promotion_active`. No
  calculation was written again.
- Cleanup (`2c9ffd6`): see section 5.

Commits: `c57b26a` (failing tests), `8329609` (code), `2c9ffd6` (cleanup).

### 4.4 The admin edit of fee rules (17 Dec)

(reconstructed from the commit history)

`f2efab6` (failing tests), then `17b3569`: `update_fee_rule` in
`fee_rule_admin.py` checks the new values with `strategy_for` before saving
them (section 6). The cleanup `4b647de` changed no fee code. In the
fee-rule route tests it only moved `insert_row` to a shared test helper
and added a `TODAY` constant.

## 5. Critique

The points come from the AI's answers of 10 and 15 Dec (I kept both chats)
and from the commits. For 13 Dec no prompt or answer was kept, and for
17 Dec only the prompt, so they have no points here.

### What was wrong

- **The fee values were fixed when the calculator was built** (10 Dec). The
  AI said itself: "The calculator reads the config once." Each strategy
  copies its values in `__init__`, so changing a fee needs a new
  `FeeCalculator`, which means a restart. That breaks "edit fees without
  redeploying" (FR-24 / US-24). The AI even named US-24 in its step 4, but
  it still chose to fail "at startup". Its test
  `test_fixed_fee_comes_from_config` only shows that the value comes from a
  dict, not that it can change while the system runs, but the AI said this
  test "proves the numbers live in config". My prompt asked only for
  "config, not hard-coded" and did not mention FR-24, so this is partly my
  prompt. Malak's `calculate_fee` takes the rule on every call. `b3f514d`
  tests that, and the no-caching test of `quote_fee` (`c57b26a`) tests a
  real edit between two quotes.
- **Its test data clashed with its promotion setup** (10 Dec). The plain
  mobile tests used the biller `topupnet`, and the default test day (5 Dec)
  was inside the `topupnet` promotion (1-10 Dec). So four tests expected the
  normal fee (3.00, 1.50, 1.00 and 5.00) but got 0.00. The run after the code
  showed it, and the AI agreed: "Four of my tests were wrong." The fix
  changed the tests, not the code: they used the default biller `electroco`
  (an electricity biller) instead. The test changes went into the code
  commit `a3a3bdd` ("add fee strategies and fix mobile tests"), not into a
  commit of their own. These tests were removed on 13 Dec with the rest of
  the FeeCalculator (`72bcbd7`).

### What was unnecessary

- **A second fee calculator** (10 Dec). Malak's strategies were already on
  main. The AI could not see them (no repository access), my prompt did not
  mention them, and I had not noticed them either. So neither of us checked
  main. The result was two sets of `FixedFee`/`PercentageFee`/`TieredFee`
  and two `to_money` helpers, which confused the team. We kept Malak's
  version and removed mine on 13 Dec (`72bcbd7`, `95a109e`). In the 15 Dec
  prompt I named her code and said not to duplicate it, and the AI reused
  it.
- **A test helper with `**kwargs`** (15 Dec). The helper `quote()` passed
  `**kwargs` on to `quote_fee`, so a reader could not see which arguments
  the tests send. The cleanup (`2c9ffd6`) gave the helper an explicit
  `has_agent=False`. Then the no-agent test would have checked the helper's
  default instead of `quote_fee`'s, so the AI also changed that test to call
  `quote_fee` directly.

### What was risky

- **A plain `KeyError` for a wrong fee type** (10 Dec, `a3a3bdd`). A typo
  such as `"fixd"` in the config gave `KeyError: 'fixd'`, a message that
  does not say what is wrong. The AI named this gap itself but did not test
  it. Its step 4 added the test (`ec30d54`) and a clear `ValueError`
  (`0ab0645`). The AI also said that other config mistakes (a missing
  `"amount"`) still gave a plain `KeyError`.
- **Python cache files in the commit** (10 Dec). The AI's file list did not
  warn about `__pycache__`, and the repository had no `.gitignore`, so
  `.pyc` files were staged. The AI's first fix forgot `tests/__pycache__`;
  my second `git status` showed it. `a3a3bdd` adds the `.gitignore` and
  removes the `.pyc` files.

## 6. Final code

Each kind of fee is a strategy object with one method, `calculate(amount)`.
`strategy_for` picks the strategy from the rule's `fee_type`.

```python
class FeeStrategy(Protocol):                          # the Strategy interface
    def calculate(self, amount: Decimal) -> Decimal: ...

class FixedFee:                                       # concrete strategies
    def calculate(self, amount): return to_money(self._fixed_amount)

class PercentageFee:
    def calculate(self, amount):
        fee = to_money(amount * self._percentage / Decimal(100))
        return max(fee, to_money(self._minimum_fee))

class TieredFee:
    def calculate(self, amount):
        return to_money(self._low if amount <= self._threshold else self._high)

def strategy_for(rule: FeeRuleLike) -> FeeStrategy:   # picks the strategy
    if rule.fee_type == "Fixed" and rule.fixed_amount is not None:
        return FixedFee(rule.fixed_amount)
    ...
    raise ValueError(f"fee rule is incomplete or has an unknown type: {rule.fee_type}")

def calculate_fee(rule, amount, today):               # the context
    ...                                               # Decimal and > 0 checks
    if is_promotion_active(rule, today):
        return to_money(RULES.promotion_fee)          # the promotion override
    return strategy_for(rule).calculate(amount)
```

`quote_fee` reads the rule from the database **on every call**
(`populate_existing=True`) and hands it to `calculate_fee`. So the strategy
is chosen at run time from data, not fixed in code.

The admin edit reuses the same selector as its check. A rule is only
stored if `strategy_for` can build a strategy from it:

```python
def update_fee_rule(session, fee_rule_id, *, fee_type, fixed_amount=None, ...):
    ...                                               # type, values and dates checked
    columns = {"fee_type": fee_type, **values, "promotion_start": ..., "promotion_end": ...}
    try:
        strategy_for(SimpleNamespace(**columns))      # the same check quote_fee relies on
    except ValueError as error:
        raise InvalidFeeRule(f"a {fee_type} fee needs ...") from error
    rule = session.get(FeeRule, fee_rule_id, with_for_update=True, populate_existing=True)
    for name, value in columns.items():
        setattr(rule, name, value)                    # unused values become NULL
    session.flush()                                   # the route audits and commits
```

The test `test_the_next_quote_uses_the_new_fixed_fee_without_a_restart`
shows the effect. A quote gives 2.50, the rule is edited to 3.00, and the
next quote in the same process gives 3.00. Another test turns a Fixed rule
into a Percentage rule, and the next quote uses `PercentageFee`.

### Roles

| Strategy pattern role | PayLink                                                    |
|-----------------------|------------------------------------------------------------|
| Strategy (interface)  | `FeeStrategy` (`calculate(amount)`)                         |
| Concrete strategies   | `FixedFee`, `PercentageFee`, `TieredFee`                    |
| Context               | `calculate_fee` (adds the promotion override), called by `quote_fee` |
| Strategy selection    | `strategy_for(rule)`, from the `fee_rules` row              |
| Configuration         | the `fee_rules` row, edited with `PUT /admin/fee-rules/{id}` |

### What it bought us

- **Edit without redeploying:** the strategy is picked from data on every
  quote, so an admin's edit, even to another fee type, applies to the next
  payment. Each edit is audited.
- **Each rule is small and tested alone:** each strategy is a few lines of
  pure Decimal arithmetic, unit-tested without a database.
- **Open for new fee kinds:** a new kind is a new class plus one line in
  `strategy_for`, and one more entry in the `fee_type` check (and the
  database CHECK). `quote_fee`, the pay flow and the commission
  calculation do not change.
- **One check for "is this rule usable":** the admin edit and the quote use
  the same `strategy_for`, so a rule an admin can save is always a rule a
  quote can use.

## Pattern to folder map

| Pattern | Folder |
|---|---|
| Strategy | `app/modules/fees_commissions/strategies/fee_strategies.py` (strategies, `strategy_for`, `calculate_fee`; Malak, `d62ca58`); used by `quote_fee` in `app/modules/fees_commissions/fee_service.py` and `update_fee_rule` in `app/modules/fees_commissions/fee_rule_admin.py` |
