# ADR-0002: Module Communication

- **Status:** Accepted
- **Date:** 2026-12-18

## Context

PayLink needs two kinds of communication. Wallet holds, releases, settlements, ledger entries, commissions, and payment state changes must be atomic. Notifications and reconciliation follow from already-committed facts and can be handled independently. The implemented event mechanism uses Redis Streams in `app/shared/events/` plus consumer workers in `app/worker.py`.

## Options considered

### 1. Direct service calls plus domain events

**Pros**

- Direct calls keep one transaction and immediate consistency for wallet/payment operations.
- Redis Streams decouple notification and reconciliation side effects.
- Existing `PaymentCompleted`, `PaymentFailed`, `PaymentUnknown`, and `SettlementFileReceived` classes define payloads.

**Cons**

- Redis availability can affect publishing.
- Worker and broker failure modes require retry, duplicate suppression, and dead-letter handling.
- A publish inside a request is not currently protected from loss if Redis fails after database commit.

### 2. REST calls between modules

**Pros**

- Uses an explicit HTTP contract and can be independently invoked.

**Cons**

- It splits a workflow across HTTP and database transactions.
- Adds latency and retry ambiguity to money operations.
- There is no demonstrated cross-service deployment need.

### 3. External Kafka or RabbitMQ broker

**Pros**

- Mature independent messaging, routing, and scalability features.

**Cons**

- Adds infrastructure and operational work that the project's current stack does not require.
- The repository already contains Redis Streams, so introducing another broker duplicates the mechanism.
- Kafka/RabbitMQ would still have the database/broker dual-write gap unless publishing were mediated by an Outbox.

### 4. Synchronous notification calls

**Pros**

- Delivers notification/provider work directly in the payment outcome path.
- Requires no Redis stream, consumer group, or worker process for notification delivery.

**Cons**

- Adds SMS/push provider latency and failures to payment outcome handling.
- A provider outage can block or complicate request and callback processing.
- Delivery retries and duplicates must be managed in the caller rather than a consumer.

## Trade-offs comparison

| Option | Same-transaction guarantee | Side-effect latency | Infrastructure | Existing fit |
|---|---|---|---|---|
| Direct calls + events | Strong for direct calls; publish gap after DB commit for events | Low/async | Redis | High |
| REST between modules | HTTP plus DB uncertainty | Medium | HTTP/network | Low |
| Kafka/RabbitMQ | Dual-write gap unless Outbox is used; broker does not replace the transaction guarantee | Async | High | Medium |
| Synchronous notifications | Direct call, provider not transactionally linked | Immediate | None beyond provider | Low |

## Decision

Use **direct service/repository calls within one SQLAlchemy session** for operations that must commit together, such as wallet debit/hold and ledger entry creation.

Use **domain events on Redis Streams** for independent side effects:

- `PaymentCompleted`, `PaymentFailed`, and `PaymentUnknown` use the `paylink.payments` stream.
- `SettlementFileReceived` uses the `paylink.settlements` stream; the settlement upload route publishes it after committing the file.
- The notifications worker consumes payment events.
- The reconciliation worker consumes settlement events, reconciles in its database session, commits, and then publishes resulting payment outcomes through `make_event_publisher` and the existing outcome hook.

Event contract and publishing:

- The event classes in `app/shared/events/events.py` are the real payload contract.
- Each `event_id` is deterministic for `(event type, business key)`: payment events use the payment reference, and settlement events use the settlement file ID.
- Payment outcomes can be published directly by the API callback/request outcome hook when Redis is configured; reconciliation outcome events are published by the reconciliation worker after commit.

Duplicate handling:

- Redis Streams delivery is at-least-once, so consumer work is deduplicated in `processed_events` using the consumer/event ID pair.

Planned improvement:

- The **Outbox pattern is the planned fix for the dual-write gap**. The database transaction should first store a durable event record for the committed business fact, and a dispatcher should publish that record and mark it delivered. This is not implemented today.

## Rejected alternatives

- **REST between modules:** rejected because a REST hop cannot replace the transaction or row-lock guarantees needed for wallet and ledger operations.
- **Kafka/RabbitMQ:** rejected for the modular monolith's current scale; Redis Streams already provides consumer groups and the team should avoid a second broker. It would also not remove the dual-write gap without an Outbox.
- **Synchronous notification calls for every payment outcome:** rejected because SMS/push delivery should not add provider latency or failure dependency to payment commit processing.

## Consequences

**Positive**

- Money operations retain immediate, transactional consistency.
- Notification and reconciliation processing can fail and retry independently.
- Redis Streams provide consumer groups and message acknowledgement; the application adds retry and dead-letter handling in `app/shared/events/consumer.py`.
- Deterministic event IDs plus `processed_events` make at-least-once delivery safe to repeat.
- Redis persistence is configured in `docker-compose.yml` with `command: redis-server --appendonly yes` and the `redis-data:/data` named-volume mount.

**Negative**

- Redis is an operational dependency, and durability of events already in streams depends on the AOF setting and the `redis-data` volume.
- Redis persistence does not close the database-commit-to-Redis-publish gap, because an event that was never published cannot be persisted.
- The **Outbox pattern is not implemented**, so Redis publication can still fail after a database commit even though the business fact remains committed.
- In-memory delivery (`InMemoryEventBus`) is useful in tests but is not durable.