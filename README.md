# Pay-Link
PayLink is a backend digital payment system. Customers and agents can pay utility bills (electricity, water, internet) and recharge mobile phones using a digital wallet.

**Project status:** Phase 2: a working system with biller integration, tests, and a delivery pipeline.

## Who Uses It
- **Customers:** pay bills and recharge phones from their wallet.
- **Agents:** make transactions on behalf of customers.
- **Billers:** the external utility and telecom providers that receive the payments.
The full list of stakeholders and user stories is in [`docs/requirements.md`](docs/requirements.md).

## Tech Stack

| Part | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, Uvicorn, SQLAlchemy, Alembic |
| Database | PostgreSQL 16 |
| Events | Redis 7 (notifications and reconciliation workers) |
| Biller calls | httpx (JSON and XML), HMAC-SHA256 signatures |
| Containers | Docker, Docker Compose |
| CI | GitHub Actions |
| Lint and tests | flake8, pytest, pytest-cov |

## Getting Started
### Run the whole system (two commands)

```bash
git clone <repo-url> && cd Pay-Link
docker compose up --build
```

Health check: `http://localhost:8000/health`

**In GitHub Codespaces:** click **Code → Codespaces → Create codespace** on the branch you want, run the two commands above in the terminal, then open the **Ports** tab and open port `8000`. Add `/health` to the URL.

### Stop the services

```bash
docker compose down
```

## Create Demo Users

Only customers can register through the API. To use the admin, support and agent routes, create the demo staff users (run it once, while the stack is up):

```bash
docker compose exec app python -m app.shared.seed_users
```

It is safe to run again: a user that already exists is left as it is. The agent also gets a wallet, for its commission.

**Development-only logins. Never use them in production.**

| Role | Email (username) | Password |
|---|---|---|
| Admin | `admin@paylink.example` | `Admin@Demo123` |
| SupportEmployee | `support@paylink.example` | `Support@Demo123` |
| Agent | `agent@paylink.example` | `Agent@Demo123` |

You can log in with the email or the phone number.

## Try a Payment

The easiest way is the interactive docs at `http://localhost:8000/docs`: click **Authorize**, enter a username and password, then use **Try it out** on each step below. The same steps with curl:

**1. Register a customer.** The answer contains `wallet.wallet_id`.

```bash
curl -X POST localhost:8000/accounts/register -H "content-type: application/json" \
  -d '{"full_name": "Test Customer", "phone_number": "01011112222", "email": "customer@example.com", "password": "Customer@123"}'
```

**2. Log in.** Copy `access_token` from the answer.

```bash
curl -X POST localhost:8000/auth/login -d "username=customer@example.com&password=Customer@123"
TOKEN=<access_token>
```

**3. Top up the wallet** (use your `wallet_id`).

```bash
curl -X POST localhost:8000/wallets/top-up -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
  -d '{"wallet_id": 1, "amount": "500.00", "method": "SimulatedCard", "idempotency_key": "topup-1", "who": "customer", "why": "demo top-up"}'
```

**4. Ask for the bill.** Find the service id with `GET /billers` and `GET /billers/{biller_id}/services`. The electricity service needs `meter_number`.

```bash
curl -X POST localhost:8000/payments/inquiry -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
  -d '{"biller_service_id": 1, "customer_inputs": {"meter_number": "123456"}}'
```

**5. Pay.** Send the `total` from step 4 as `expected_total`.

```bash
curl -X POST localhost:8000/payments -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
  -d '{"biller_service_id": 1, "customer_inputs": {"meter_number": "123456"}, "idempotency_key": "pay-1", "expected_total": "<total>"}'
```

The answer shows the payment `reference` and its state (`Completed` for ElectroCo after about one second). Check it later with `GET /payments/{reference}`. Sending the same `idempotency_key` again returns the same payment; it does not pay twice.

## Services

| Service | Port | Description |
|---|---|---|
| `app` | 8000 | FastAPI application (also runs the re-query scheduler) |
| `migrate` | - | Runs the Alembic migrations and the seed data, then stops |
| `db` | 5432 | PostgreSQL database |
| `redis` | - | Event channel between the app and the workers |
| `notifications-worker` | - | Sends SMS and push notifications and saves them |
| `reconciliation-worker` | - | Reconciles an uploaded settlement file (event from Redis) |
| `electroco` | 9001 | Mock biller: REST + JSON |
| `aquaco` | 9002 | Mock biller: XML, slow (2 to 4 s) |
| `topupnet` | 9003 | Mock biller: accepts first, calls back later |

Development database settings (not for production):

| Variable | Value |
|---|---|
| `POSTGRES_USER` | `paylink` |
| `POSTGRES_PASSWORD` | `paylink` |
| `POSTGRES_DB` | `paylink` |

Development-only secrets are set in `docker-compose.yml`. Do not use them in production.

| Variable | Value | Used for |
|---|---|---|
| `JWT_SECRET_KEY` | `dev-only-jwt-secret-change-me` | Signing login tokens |
| `ELECTROCO_SECRET` | `dev-only-electroco-secret` | Signing ElectroCo v2 requests |
| `TOPUPNET_SECRET` | `dev-only-topupnet-secret` | Checking TopUpNet callback signatures. The `app` and the `topupnet` mock must have the same value, or every callback gets `401`. |

## Mock Billers

Each mock has `POST /admin/mode` to control its behaviour during tests:

```bash
curl -X POST localhost:9001/admin/mode -H "content-type: application/json" -d '{"delay": 12}'
curl -X POST localhost:9002/admin/mode -H "content-type: application/json" -d '{"mode": "refuse"}'
curl -X POST localhost:9003/admin/mode -H "content-type: application/json" -d '{"mode": "fail"}'
```

- `{"delay": 12}`: a slow answer. The adapter returns Unknown after the 10-second timeout.
- `{"mode": "fail"}`: the mock returns HTTP 500.
- `{"mode": "refuse"}`: the mock refuses the payment.

Reset a mock with `{"mode": "ok", "delay": 0}`.

## Biller Adapters

Each biller has an adapter behind one interface (`BillerAdapter`), and a factory picks the adapter by integration key. Outcomes:

- **SUCCESS:** the biller confirmed the payment.
- **FAILED:** the biller clearly refused the payment (only an explicit refusal with a code).
- **PENDING:** accepted, final result arrives by callback (TopUpNet).
- **UNKNOWN:** timeout, server error, or an unclear answer. Money stays held.

Adapters never raise on biller problems. Account numbers and references are URL-escaped before they are sent.

 
## API

FastAPI serves interactive docs for all **36 endpoints** at [`http://localhost:8000/docs`](http://localhost:8000/docs). The main route groups:

- **Health:** `GET /health`.
- **Accounts and login:** `/accounts/register` (customers only), `/auth/login`.
- **Wallets:** `/wallets/...`: balance, top-up, hold, release, settle.
- **Payments:** `/payments/inquiry`, `POST /payments`, `GET /payments/{reference}`.
- **Biller catalog:** `/billers` and `/billers/{biller_id}/services` (any logged-in user).
- **Refunds:** `/refunds/...`: request, approve, reject, credit.
- **Biller callbacks:** `POST /callbacks/topupnet`. It needs an `X-Callback-Signature` header (HMAC-SHA256 of the raw body, with `TOPUPNET_SECRET`). Unsigned or wrongly signed requests get `401`.
- **Support:** `/support/accounts/...` (block, unblock) and `/support/payments/{reference}`.
- **Admin:** `/admin/...` (billers, services, fee rules, daily limits, verify a customer, daily totals) and `/admin/reconciliation/...` (upload a settlement file, reconcile, report). Admin actions are audited.

### Known behaviour: velocity block

After the velocity block fix, a customer who makes too many payments in a short time is blocked for 10 minutes. During those 10 minutes the user gets `403` on **every** request, not only on payments, because `get_current_user` (`app/shared/auth/dependencies.py`) refuses all Blocked users. This is accepted behaviour. The block ends by itself after 10 minutes, or a support employee can unblock the user earlier.

## Tests and Coverage

```bash
pytest --cov --cov-report=term
```

Coverage is measured on the `app` package, excluding tests and migrations (see `.coveragerc`). The gate is 70%. Current total: **95%**.

### Continuous Integration

On every push and pull request, GitHub Actions runs:
1. **Lint** with flake8
2. **Test** with pytest
3. **Build** the Docker image, start the stack with Docker Compose, and check `/health`

## Rollback

If the health check fails on `main`, the pipeline checks out the previous commit, redeploys, and checks again. To roll back manually:

```bash
git checkout <sha> && docker compose up -d --build
```

GitHub runners are discarded after each job, so the pipeline rollback demonstrates the mechanism. It is not a production rollback.

## Project Structure

```
Pay-Link/
├── .github/workflows/
│   └── ci.yml                    # CI pipeline
├── app/                          # FastAPI application
│   ├── config/                   # Business rules and biller settings
│   ├── modules/
│   │   ├── accounts_wallet/
│   │   ├── biller_catalog/
│   │   ├── biller_integration/   # Adapters, factory, callbacks
│   │   ├── fees_commissions/
│   │   ├── fraud_checks/
│   │   ├── notifications/
│   │   ├── payment_processing/
│   │   ├── reconciliation/
│   │   └── support/
│   └── main.py
├── mock_billers/                 # ElectroCo, AquaCo, TopUpNet mock servers
├── scripts/
│   └── healthcheck.sh            # Retry-based health check
├── tests/                        # Automated tests
├── docs/
│   ├── requirements.md
│   ├── design/                   # Diagram source files
│   ├── patterns/                 # Design pattern notes
│   ├── adr/                      # Architecture decision records
│   ├── prompt-log.md             # AI suggestions accepted or rejected
│   ├── deployment-comparison.md  # Local vs VM vs managed container
│   └── electroco-v2-diff.txt     # Evidence for the ElectroCo v2 change
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── requirements-dev.txt
```

## Documentation

- **Requirements:** [`docs/requirements.md`](docs/requirements.md)
- **Design pattern notes** in [`docs/patterns/`](docs/patterns/):
  - [Adapter and Factory](docs/patterns/adapter-factory.md): biller adapters
  - [State](docs/patterns/state.md): payment states
  - [Strategy](docs/patterns/strategy.md): fee calculation
  - [Command](docs/patterns/command.md): re-query and nightly jobs
  - [Chain of Responsibility](docs/patterns/chain-of-responsibility.md): fraud checks
  - [Observer](docs/patterns/observer.md): notifications
- **Pattern to folder mapping:** [`docs/pattern-to-folder-mapping.md`](docs/pattern-to-folder-mapping.md)
- **Architecture decisions:** [`docs/adr/`](docs/adr/)
- **Quality analysis:** [`docs/quality-analysis.md`](docs/quality-analysis.md)
- **Hard cases:** [`docs/hard-cases.md`](docs/hard-cases.md)
- **Prompt log:** [`docs/prompt-log.md`](docs/prompt-log.md)
- **Deployment comparison:** [`docs/deployment-comparison.md`](docs/deployment-comparison.md)
- **Design diagrams** in [`docs/design/`](docs/design/): Use Case, Domain Class, Sequence (Pay a Bill), Sequence (Refund a Failed Payment), Payment State, ER

## Team

| Member | Name | Phase 2 role |
|---|---|---|
| 1 | Rahma Elkholy | Payment core: Payment Processing, re-query scheduler, fees and commissions, reconciliation, admin and biller catalog |
| 2 | Malak Ahmed | Wallet, database and notifications: database and migrations, accounts and wallet, fee strategies, fraud checks, support and roles API |
| 3 | Sara Hany | Billers, DevOps and delivery: mock billers, biller integration, ElectroCo v2 change, CI/CD, Docker, report and video |
| 4 | Reem Hussein | Architecture and quality: ADRs, quality analysis, hard-case tests, load test, event bus and notifications |
