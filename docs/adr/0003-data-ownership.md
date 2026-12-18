# ADR-0003: Data Ownership

- **Status:** Accepted
- **Date:** 2026-12-18

## Context

PayLink uses one PostgreSQL 16 database, SQLAlchemy models under `app/modules/`, and Alembic migrations under `migrations/`.
Models reference another module's tables through plain foreign-key columns such as `payment_id`, `customer_id`, and `biller_id`; they do not normally create cross-module SQLAlchemy `relationship()` objects.
Ownership must therefore be explicit and governed by module service boundaries for maintainability.

## Options considered

### 1. Single database with module-owned tables

**Pros**

- Preserves foreign keys and PostgreSQL ACID transactions.
- Modules keep a clear model/service boundary.
- Simple migration and deployment operations for the current team.

**Cons**

- A module can accidentally query another module's tables without an enforced database boundary.
- Shared capacity and schema deployment coupling remain.

### 2. Database-per-service

**Pros**

- Physical isolation and independent schemas/deployment.
- Stronger enforcement of service ownership.

**Cons**

- Cross-wallet/payment operations require distributed transactions or replication.
- Adds infrastructure, migration, and consistency complexity.
- No process/service separation exists in the modular monolith.

### 3. Shared tables without ownership

**Pros**

- Fast implementation and no explicit data contracts.

**Cons**

- Any module can change another module's schema or invariants.
- This is the least maintainable option and already conflicts with the repository's service/repository organization.

## Trade-offs comparison

| Option | ACID cross-module work | Ownership clarity | Operational complexity | Existing fit |
|---|---|---|---|---|
| Single DB, owned tables | Strong | High | Low | High |
| Database-per-service | Distributed only | Very high | High | Low |
| Shared tables | Strong but uncontrolled | Low | Low | Low |

## Decision

The target rule is to use **one PostgreSQL database**, with every module owning the tables below and exposing all changes through its service layer.
Other modules should read values only through a documented service/query API or an immutable event.
Direct imports and direct queries of another module's models are deviations from this target rule.
Calling another module's service is the allowed path.

| Module | Owned tables |
|---|---|
| Accounts and Wallet | `users`, `verification_levels`, `wallets`, `system_accounts`, `ledger_entries`, `audit_records`, `refunds` |
| Payment Processing | `payments`, `payment_state_changes` |
| Biller Catalog | `billers`, `biller_services` |
| Fees and Commissions | `fee_rules`, `commissions` |
| Fraud Checks | `fraud_rules` |
| Notifications | `notifications` |
| Reconciliation | `settlement_files`, `settlement_lines`, `reconciliation_reports`, `reconciliation_differences` |
| Shared event infrastructure | `processed_events` |

The modules Biller Integration and Support have application logic but no module-owned table: Biller Integration owns adapter/config behavior, and Support provides operations over existing users and payments.

Cross-module foreign keys remain in the physical schema. SQLAlchemy models use plain foreign-key columns instead of cross-module relationships, so ownership does not become a Python import graph. Ledger top-up deduplication uses the unique `(wallet_id, idempotency_key)` constraint in `ledger_entries`.

`wallet_service` is the only production service responsible for hold, release, and settlement balance changes across `wallets` and `ledger_entries`. A literal rule that "only `wallet_service` writes these tables" is not supported: `account_service` creates initial `Wallet` rows, while `topup_service` and `refund_service` append ledger entries through `ledger_service.create_entry`. The shared append primitive is part of the Accounts and Wallet module, so it does not cross module ownership.

## Current deviations

There are five direct-model deviations from the target rule: four read exceptions and one write exception.
Calling module service functions such as `complete_payment`, `fail_payment`, `top_up`, `hold_funds`, `release_funds`, and `settle_funds` is not an exception.

### Read exceptions

- **Support -> Users and Payments:** `app/modules/support/services/payment_search_service.py` imports `User`, `Payment`, and `PaymentStateChange` and directly selects them; `app/modules/support/services/account_management_service.py` also imports `User` and directly loads target and actor records.
- **Fraud Checks -> Users and Payments:** `app/modules/fraud_checks/repositories/fraud_repository.py` imports `User` and `Payment` and directly queries customer and payment history data.
- **Payment Processing -> Users:** `app/modules/payment_processing/routes/payment_routes.py` and `app/modules/payment_processing/routes/dependencies.py` import `User` and directly query user IDs or phone numbers.
- **Accounts and Wallet -> Payments:** `app/modules/accounts_wallet/services/refund_service.py` imports `Payment` and directly reads payment state for refund eligibility.

### Write exceptions

- **Support -> Users:** `app/modules/support/services/account_management_service.py` directly changes `status`, `blocked_until`, and `block_reason` on `User` rows and calls `session.flush()`.
- These writes should be routed through an Accounts and Wallet account-status service rather than mutating `User` models from Support.

Payment Processing calls Accounts and Wallet services, while `refund_service` in Accounts and Wallet reads `Payment` directly, so the two modules depend on each other; the recommended fix is an owner-module query interface for payment state used by refunds.

Production Payment Processing code calls Accounts and Wallet service functions for top-ups, holds, releases, and settlements.
It does not directly import `Wallet` or `LedgerEntry` models in `pay_flow.py` or `payment_outcomes.py`.

Reconciliation uses Payment Processing package interfaces for payment summaries and mutations.
It does not have a direct Payment Processing model-query exception in the reconciler itself.

## Rejected alternatives

- **Database-per-service:** rejected because payment holds, ledger entries, wallet balances, fees, and commissions must be committed together and are not currently separate deployables.
- **Shared tables without ownership:** rejected because it removes invariant boundaries and makes changes to `payments`, `wallets`, or `ledger_entries` harder to review.

## Consequences

**Positive**

- Existing transactions and foreign keys remain valid.
- The module model names correspond to an understandable table map.
- Shared event deduplication is kept separate from business-module tables.

**Negative**

- Ownership is a development convention; PostgreSQL does not enforce module boundaries.
- Cross-module references can become brittle during schema evolution.
- An extracted service would later need data-copy, replication, or migration work.
- Four read deviations and one write deviation already exist, so direct model coupling must be reduced rather than assumed absent.

**Recommended improvements**

- Add owner-module query interfaces and route cross-module reads through them.
- Route Support account-status writes through an Accounts and Wallet service.
- Add an import-linter or equivalent dependency rule to detect direct cross-module model imports.
- Consider PostgreSQL schemas or database roles per module if the system later separates deployables.
