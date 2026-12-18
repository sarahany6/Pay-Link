-- NFR-01 checks after a load test. Run it against the database that took the load:
--   docker compose exec -T db psql -U paylink -d paylink < tests/load/check_integrity.sql
-- Every "problem" query must return 0 rows.

\echo '--- payments by state'
SELECT state, count(*) FROM payments GROUP BY state ORDER BY state;

\echo '--- problem: a wallet with a negative Available or Held balance'
SELECT wallet_id, bucket, sum(amount) AS balance
FROM ledger_entries WHERE wallet_id IS NOT NULL
GROUP BY wallet_id, bucket HAVING sum(amount) < 0;

\echo '--- problem: a payment charged more than once'
SELECT payment_id, count(*) AS charges
FROM ledger_entries WHERE entry_type = 'Charge'
GROUP BY payment_id HAVING count(*) > 1;

\echo '--- problem: a Completed payment without exactly one Charge'
SELECT p.id, p.reference FROM payments p
WHERE p.state = 'Completed'
  AND (SELECT count(*) FROM ledger_entries l
       WHERE l.payment_id = p.id AND l.entry_type = 'Charge') <> 1;

\echo '--- problem: the same idempotency key used for two payments'
SELECT customer_id, idempotency_key, count(*) AS payments
FROM payments GROUP BY customer_id, idempotency_key HAVING count(*) > 1;

\echo '--- minimum Available balance over all wallets (must be >= 0)'
SELECT min(balance) AS minimum_available_balance FROM (
  SELECT sum(amount) AS balance FROM ledger_entries
  WHERE wallet_id IS NOT NULL AND bucket = 'Available' GROUP BY wallet_id) AS balances;

\echo '--- money movements without an audit record (must be 0)'
SELECT count(*) AS without_audit FROM ledger_entries WHERE audit_record_id IS NULL;
