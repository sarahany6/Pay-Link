# Quality Analysis

## Performance

ADR-1's modular monolith avoids network hops and distributed coordination for payment, hold, commission, and ledger operations, so PostgreSQL can complete them in one local transaction. Shared session and repository patterns keep SQLAlchemy flushes explicit. The negative risk is Redis publishing and notification work: a Redis outage or slow stream consumer can affect request latency only in API outcome callbacks; reconciliation workers publish separately after commit. Row locking and reconciliation scans can also increase lock or query duration under concurrency. Mitigate by indexing hot lookup columns, retaining `SELECT ... FOR UPDATE`, bounding Redis publish timeouts, using workers for side effects, and measuring p95 payment/top-up latency. A durable Outbox (ADR-2) would add a database write but keep broker delay off the payment-critical path.

## Availability

ADR-1 deploys the API and `app/worker.py` processes against shared PostgreSQL and Redis dependencies, eliminating distributed RPC but providing no independent module failover. ADR-2's Redis Streams provide at-least-once delivery; `processed_events` prevents duplicate consumer work, and retry/dead-letter logic preserves failed messages. Direct Redis publication remains a gap: it is not atomic with database commit, so an event can be lost. Redis should have persistence and monitoring, while workers should retry transient failures. The planned Outbox should durably record events before broker dispatch. PostgreSQL pool pre-ping, health checks, and rollback/close behavior reduce request-side database failures.

## Modifiability

ADR-3's module folders and owned tables make localized changes practical. Direct service calls and one shared database support tightly coupled money operations without transport churn. ADR-2's typed event classes let notification and reconciliation implementations evolve separately. Verified implementation patterns include adapter/factory biller integration, explicit payment-state classes, and SMS/push observer classes. Risks are cross-module table imports, direct foreign keys, and Redis payload compatibility. An envelope or versioning convention and module-owned query APIs would reduce coupling. Tests at module and route levels should remain the change gate.

| Decision | Performance impact | Availability impact | Modifiability impact |
|---|---|---|---|
| Modular monolith | + Fast local transactions; - shared resource contention | + No cross-service RPC; - process/database shared failure | + Local deployment; - module coupling risk |
| Service calls + Redis events | + Critical work is local; - Redis may affect publishing | + Independent retry for side effects; - publish gap exists | + Side effects evolve independently |
| Single DB, module-owned tables | + Strong ACID queries; - shared capacity/schema | + One-consistency source; - shared database outage | + Clear ownership; - extraction later requires migration |
