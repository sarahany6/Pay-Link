# Prompt Log

| Date | Author | Stage | Tool and model | Prompt | Summary of answer | Verdict (accepted, fixed, rejected) and why |
|---|---|---|---|---|---|---|
| 2026-12-10, 2026-12-14, 2026-12-15 | Member 1 | Phase 2: payment life cycle (State pattern) | Claude | Three task prompts: the state machine (10 Dec), transition() (13-14 Dec), payment outcomes (15 Dec); shortened text in docs/patterns/state.md, section 3 | c1f3775: PaymentState (allowed_next, transition_to), one class per state, state_for (ValueError for an unknown name), five doubts listed by the AI; 39f1e64: create_payment and transition each built the history row; 80f266c: complete_payment / fail_payment, with the state names typed again as strings | Accepted with fixes: relative imports → full paths before committing c1f3775; extra PaymentState export kept (harmless); duplicate history-row code → one helper _write_state_change (c0b2416); state names taken from the state classes and an unused return value removed (a3c5ed7); 50cc21c's AI-written message does not mention its 57 lines of tests (not changed, already on main); "state objects are never equal" and "one error for two mistakes" accepted, the second fixed by a test. See the critique in docs/patterns/state.md |
| 2026-12-16 | Member 1 | Phase 2: re-query scheduler (Command pattern) | Claude | Task prompt for the re-query scheduler (full text in docs/patterns/command.md, section 3) | b37fc0f: RequeryPaymentCommand, run_due_requeries, a stale SentToBiller sweep as a plain function with its own copy of the run-each-job loop, the in-process scheduler; Reconciliation imported get_on_outcome from payment_processing.routes.dependencies | Fixed in 3617502: pattern only half applied (sweep not a command, no shared interface) → PaymentJob + MarkStaleUnknownCommand; two invokers → one _run_each; duplicate _failure_reason → shared status_reason_or; old "known gap" comments rewritten; Reconciliation reached into Payment's routes and main.py built the notifier twice → one notifier in app.state.on_outcome. No test failed (design problems); see the critique in docs/patterns/command.md |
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