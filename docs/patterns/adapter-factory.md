# Pattern: Adapter + Factory

Owner: Member 3 (Billers). Module: `app/modules/biller_integration/`.

## 1. Problem

PayLink pays bills through three outside billers that speak different
protocols:

- ElectroCo: REST + JSON, answers at once.
- AquaCo: XML, slow (2 to 4 s), its own error codes.
- TopUpNet: accepts the payment first, sends the real result later by callback.

The payment module must treat all three the same way. Adding a fourth biller
must not change any other module (hard case 8, NFR-04).

## 2. Code before

<PASTE the first version of the adapter code the AI gave you, or a simple
if/elif version written before the adapters existed. If you have no such
version, say so here and describe the naive approach you would have used:
one function with `if biller == "electroco": ... elif ...`.>

## 3. AI prompt

<PASTE the exact prompt you sent to the AI, copied from your chat.>

## 4. AI answer

<PASTE the answer, or the key parts of it, copied from your chat.>

## 5. My critique

What was wrong:
- The AI's version returned FAILED when a biller answer was unclear. A PENDING
  or unreadable answer would release the customer's hold while the biller may
  still have charged. Changed so that only an explicit refusal is FAILED;
  everything unclear is UNKNOWN (money stays held).
- Parsing errors from the biller (non-JSON or broken XML) raised exceptions.
  The brief says adapters never raise on biller problems. Fixed with
  `json_or_none()` and `ParseError` handling.

What was unnecessary:
- The first shared helper included a JSON parser that the XML adapter could
  not use. Kept only behaviour every biller shares (`outcome_for_status`).
  Format code stays in each adapter.

What was risky:
- Account numbers and references went raw into the URL path. A value such as
  `123/../../admin/mode` changed which endpoint was called on the biller.
  Fixed with `path_segment()` (URL escaping).
- The TopUpNet callback accepted any caller and could crash on list values.
  Fixed with an HMAC-SHA256 signature check (fail closed when the secret is
  empty) and type checks that return 400.

## 6. Final code

- `app/modules/biller_integration/adapters/base.py`: the common interface
- `app/modules/biller_integration/adapters/common.py`: shared behaviour only
- `app/modules/biller_integration/adapters/electroco.py`
- `app/modules/biller_integration/adapters/aquaco.py`
- `app/modules/biller_integration/adapters/topupnet.py`
- `app/modules/biller_integration/factory.py`: the registry (Factory)
- `app/modules/biller_integration/callbacks.py`: TopUpNet callback endpoint

Tests that pin the behaviour: `app/modules/biller_integration/tests/`.

## Pattern to folder map

| Pattern | Folder |
|---|---|
| Adapter | `app/modules/biller_integration/adapters/` |
| Factory | `app/modules/biller_integration/factory.py` |
