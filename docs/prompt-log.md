# Prompt Log

| Date | Author | Stage | Tool and model | Prompt | Summary of answer | Verdict (accepted, fixed, rejected) and why |
|---|---|---|---|---|---|---|
## Entry: ElectroCo answers that are not JSON
- AI suggestion: call response.json() directly in pay() and inquire().
- Rejected/fixed: an HTML answer raised JSONDecodeError, breaking the rule that adapters never raise.
- Test: test_non_json_answer_is_unknown.
- Fix: json_or_none() in common.py; bad bill answers raise BillerUnavailableError.

## Entry: AquaCo unclear answers marked FAILED
- AI suggestion: any answer that is not OK becomes FAILED.
- Rejected/fixed: a PENDING or unreadable answer would release the hold while AquaCo may have charged.
- Test: test_unclear_answer_is_unknown_not_failed (parametrized).
- Fix: FAILED only for Status=ERROR with a code; everything else is UNKNOWN.

## Entry: TopUpNet callback without authentication
- AI suggestion: accept any POST to /callbacks/topupnet.
- Rejected/fixed: anyone could complete any payment.
- Tests: test_unsigned_callback_is_rejected, test_wrong_signature_is_rejected, test_empty_secret_rejects_everything.
- Fix: HMAC-SHA256 over the raw body; fails closed when the secret is empty.

## Entry: TopUpNet callback list value crashed with 500
- AI suggestion: use payload values directly.
- Rejected/fixed: a list as status caused an unhashable-key 500.
- Test: test_bad_payload_is_400.
- Fix: type checks in parse_topupnet_callback; the endpoint returns 400.

## Entry: Account number in the URL path
- AI suggestion: f"/bills/{account_number}".
- Rejected/fixed: a value like 123/../../admin/mode changed the endpoint called on the biller.
- Test: test_account_number_cannot_change_the_path (all three adapters).
- Fix: quote(value, safe="") in path_segment().