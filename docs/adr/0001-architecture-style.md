# ADR-0001: Architecture Style

- **Status:** Accepted
- **Date:** 2026-12-18

## Context

PayLink is a FastAPI/PostgreSQL backend divided into `accounts_wallet`, `payment_processing`, `biller_catalog`, `biller_integration`, `fees_commissions`, `fraud_checks`, `notifications`, `reconciliation`, and `support`. Money movements, audit records, holds, commissions, refunds, and payment state changes require consistency. The team is small. The repository is a **single codebase and uses a single PostgreSQL database**, deployed as an API process plus one or more worker processes started from `app/worker.py`.

## Options considered

### 1. Modular monolith

**Pros**
- Keeps related database operations in the API process in one ACID transaction.
- Module boundaries remain clear through folders, models, routes, and service layers.
- Lowest operational and deployment cost for the current team.

**Cons**
- All modules share the same runtime and database, so failures and scaling are coupled.
- Discipline is required to prevent module coupling and shared-model bypasses.

### 2. Microservices

**Pros**
- Independent deployment and scaling of modules.
- Smaller technology and ownership units after organizational growth.

**Cons**
- Adds network failures, distributed transactions, and operational infrastructure.
- Cross-service wallet/payment work would weaken simple PostgreSQL consistency.
- Unnecessary for the current team and repository size.

### 3. Plain layered monolith

**Pros**
- Simple routing, service, and data access organization.
- Minimal architectural ceremony.

**Cons**
- No explicit module ownership or domain boundaries.
- Large changes can spread across one flat codebase.
- Does not represent the existing module structure as clearly.

## Trade-offs comparison

| Option | Transaction consistency | Operational complexity | Development speed | Independent scaling |
|---|---|---|---|---|
| Modular monolith | Strong | Low-medium | High | Limited |
| Microservices | Weak/complex | High | Lower initially | Strong |
| Plain layered monolith | Strong | Low | Medium | Limited |

## Decision

PayLink will use a **Modular Monolith**. It matches the existing `app/modules/` structure and retains PostgreSQL ACID transactions for wallet debits, ledger entries, payment state, audit records, and commissions. Modules communicate in-process for operations that share a transaction and asynchronously for side effects. The API and workers are separate runtime processes, but they share the same codebase and database rather than being independently deployed services.

## Rejected alternatives

- **Microservices:** rejected because money operations need atomicity, the team is small, and the repository uses one codebase and one database for an API process plus worker processes. Network partitions and distributed sagas would add risk without a demonstrated need.
- **Plain layered monolith:** rejected because it would provide less explicit ownership and could allow data access to spread without module boundaries.

## Consequences

**Positive**
- Existing services can commit wallet and payment changes atomically.
- The repository can be developed, tested, and deployed as one unit.
- Module boundaries support later extraction if operational evidence justifies it.

**Negative**
- A resource-heavy module can compete with other modules for process and database capacity.
- Shared database coupling and import discipline can create hidden dependencies.
- Cross-module event delivery requires additional workers and broker operations.
