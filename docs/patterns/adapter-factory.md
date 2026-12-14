# Pattern: Adapter + Factory

Owner: Member 3 (Billers). Module: `app/modules/biller_integration/`.

## 1. Problem

PayLink pays bills through three outside billers that speak different protocols:

- **ElectroCo:** REST + JSON, answers at once.
- **AquaCo:** XML, slow (2 to 4 s), its own error codes.
- **TopUpNet:** accepts the payment first, sends the real result later by callback.

The payment module must treat all three the same way. Adding a fourth biller must not change any other module (hard case 8, NFR-04).

## 2. Code before

The first version of the adapters, written before the tests found the problems.

**ElectroCo, payment answer (first version):**

```python
@staticmethod
def _payment_result(response: httpx.Response) -> BillerResult:
    if response.status_code == 200:
        data = response.json()          # raises on an HTML answer
        if data.get("status") == "SUCCESS":
            return BillerResult(
                BillerOutcome.SUCCESS,
                biller_reference=data.get("biller_reference"))
    if response.status_code == 422:
        code = response.json().get("code")
        return BillerResult(
            BillerOutcome.FAILED,
            error_code=code,
            reason=f"The biller refused the payment ({code})")
    return BillerResult(
        BillerOutcome.UNKNOWN,
        reason=f"Unexpected biller answer ({response.status_code})")
```

**AquaCo, payment answer (first version):**

```python
@staticmethod
def _payment_result(text: str) -> BillerResult:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return BillerResult(
            BillerOutcome.UNKNOWN, reason="Unreadable biller answer")
    if root.findtext("Status") == "OK":
        return BillerResult(
            BillerOutcome.SUCCESS, biller_reference=root.findtext("Ref"))
    code = root.findtext("Code")           # anything not OK was treated as a refusal
    return BillerResult(
        BillerOutcome.FAILED,
        error_code=code,
        reason=ERROR_REASONS.get(code, f"The biller refused ({code})"))
```

**TopUpNet callback endpoint (first version, no authentication):**

```python
@router.post("/callbacks/topupnet")
def topupnet_callback(payload: dict):
    reference, result = parse_topupnet_callback(payload)
    if _handler is not None:
        _handler(reference, result)
    return {"received": True}
```

## 3. AI prompt

The prompts I sent in this chat, in order:

1. "What do I need to do as Member 3, step by step, so I can finish today?" (with the team brief PDF attached).
2. "Give me the codes of the first 5 phases and how to make everything in detail."
3. "What can be improved?" (after the ElectroCo adapter passed its tests, asking what to refactor).
4. Must-fix review, pasted as three findings:
   - "AquaCo marks unclear answers as FAILED. Anything that parses as XML but isn't `<Status>OK</Status>` becomes FAILED. FAILED releases the hold, so if AquaCo actually processed the payment, PayLink refunds the customer. It also contradicts base.py, which says an unclear answer is UNKNOWN."
   - "The callback endpoint has no authentication. POST /callbacks/topupnet returns 200, so anyone can complete any payment. A status that is a list also crashes with a 500 (unhashable dict key)."
   - "The account number goes raw into the URL path. An account of 123/../../admin/mode makes the adapter call /admin/mode on the biller."

## 4. AI answer

**Interface (`base.py`):** a common `BillerAdapter` with `inquire`, `pay` and `query_status`, and a `BillerResult(outcome, biller_reference, error_code, reason)`. Four outcomes: SUCCESS, FAILED, PENDING, UNKNOWN. A timeout returns UNKNOWN instead of raising, because money may already have moved.

**Factory (`factory.py`):** a registry from integration key to adapter class. Adding a biller means one adapter file, one registry line and one config entry.

```python
_REGISTRY = {
    "electroco": ElectroCoAdapter,
    "aquaco": AquaCoAdapter,
    "topupnet": TopUpNetAdapter,
}

def get_adapter(integration_key: str) -> BillerAdapter:
    if integration_key not in _REGISTRY:
        raise UnknownBillerError(integration_key)
    return _REGISTRY[integration_key](BILLERS[integration_key])
```

**Fix for the findings:** the answer proposed the changes in section 6 below, each with a test written first.

## 5. My critique

**What was wrong**
- The first version returned FAILED for unclear AquaCo answers. A PENDING or unreadable answer would release the customer's hold while the biller may still have charged. Now only an explicit refusal (`Status=ERROR` with a code) is FAILED. Everything unclear is UNKNOWN, so the money stays held.
- ElectroCo called `response.json()` directly. An HTML answer raised `JSONDecodeError`, which breaks the rule that adapters never raise on biller problems. A test (`test_non_json_answer_is_unknown`) exposed it.
- The TopUpNet callback accepted any caller, so anyone could complete any payment. It also crashed with a 500 when `status` was a list.

**What was unnecessary**
- The first shared helper contained a JSON parser that the XML adapter could not use. Only behaviour every biller shares stays in `common.py` (status mapping and URL escaping). Format code stays in each adapter.

**What was risky**
- Account numbers went raw into the URL path. A value such as `123/../../admin/mode` changed the endpoint called on the biller. Fixed with `path_segment()` (URL escaping).
- The callback secret comes from an environment variable. That is acceptable for the lab, but production needs a secret manager.

## 6. Final code

**ElectroCo, payment answer (after):**

```python
@staticmethod
def _payment_result(response: httpx.Response) -> BillerResult:
    data = json_or_none(response)
    if data is None:
        return BillerResult(
            BillerOutcome.UNKNOWN, reason="Unreadable biller answer")
    if response.status_code == 200 and data.get("status") == "SUCCESS":
        return BillerResult(
            BillerOutcome.SUCCESS,
            biller_reference=data.get("biller_reference"))
    if response.status_code == 422:
        code = data.get("code")
        return BillerResult(
            BillerOutcome.FAILED,
            error_code=code,
            reason=f"The biller refused the payment ({code})")
    return BillerResult(
        BillerOutcome.UNKNOWN,
        reason=f"Unexpected biller answer ({response.status_code})")
```

**AquaCo, payment answer (after):**

```python
@staticmethod
def _payment_result(text: str) -> BillerResult:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return BillerResult(
            BillerOutcome.UNKNOWN, reason="Unreadable biller answer")
    status = root.findtext("Status")
    if status == "OK":
        return BillerResult(
            BillerOutcome.SUCCESS, biller_reference=root.findtext("Ref"))
    code = root.findtext("Code")
    if status == "ERROR" and code:
        return BillerResult(
            BillerOutcome.FAILED,
            error_code=code,
            reason=ERROR_REASONS.get(code, f"The biller refused ({code})"))
    # PENDING, empty or an unknown page may still have been processed.
    return BillerResult(
        BillerOutcome.UNKNOWN, reason="Unclear biller answer")
```

**URL escaping (all three adapters, `common.py`):**

```python
def path_segment(value: str) -> str:
    """Escape a value so it stays one URL path segment."""
    return quote(value, safe="")
```

Used as `self._client.get(f"/bills/{path_segment(account_number)}")`.

**TopUpNet callback (after):** the endpoint checks the HMAC signature before anything else. It returns 401 when the signature is missing or wrong, and always when the secret is empty. It returns 400 for bad JSON or non-string fields.

```python
def _signature_ok(secret: str, raw: bytes, provided: str | None) -> bool:
    if not secret or not provided:      # fail closed when unconfigured
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


@router.post("/callbacks/topupnet")
async def topupnet_callback(request: Request):
    raw = await request.body()
    secret = BILLERS["topupnet"].secret
    if not _signature_ok(secret, raw, request.headers.get(SIGNATURE_HEADER)):
        raise HTTPException(status_code=401, detail="Bad callback signature")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Body is not JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Body must be an object")
    try:
        reference, result = parse_topupnet_callback(payload)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"Bad payload: {exc}") from exc
    if _handler is not None:
        _handler(reference, result)
    return {"received": True}
```

**Tests that pin this behaviour:** `app/modules/biller_integration/tests/` (`test_aquaco_adapter.py`, `test_electroco_adapter.py`, `test_topupnet_adapter.py`, `test_callbacks.py`, `test_factory.py`).

## Pattern to folder map

| Pattern | Folder |
|---|---|
| Adapter | `app/modules/biller_integration/adapters/` |
| Factory | `app/modules/biller_integration/factory.py` |
