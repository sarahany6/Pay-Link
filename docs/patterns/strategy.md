# Strategy pattern: service fees

**Where:** `app/modules/fees_commissions/strategies/fee_strategies.py` (the
strategies, `strategy_for` and `calculate_fee`), used by `quote_fee` in
`app/modules/fees_commissions/fee_service.py`. An admin edits a rule with
`update_fee_rule` (`app/modules/fees_commissions/fee_rule_admin.py`), through
`PUT /admin/fee-rules/{id}`.

## Problem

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

## Code before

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

## Final code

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

## AI critique

_(to be written by Member 1)_
