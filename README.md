# Pay-Link
PayLink is a backend digital payment system. Customers and agents can pay utility bills (electricity, water, internet) and recharge mobile phones using a digital wallet.

**Project status:** Phase 1 (requirements, design and DevOps foundation).
Phase 2 (working system with biller integration, tests, and a delivery pipeline).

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

## Services

| Service | Port | Description |
|---|---|---|
| `app` | 8000 | FastAPI application |
| `db` | 5432 | PostgreSQL database |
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
 
| Method | Path | Description |
|---|---|---|
| GET | `/health` | Health check, returns `{"status": "ok"}` |
| POST | `/callbacks/topupnet` | TopUpNet result callback. Requires an `X-Callback-Signature` header (HMAC-SHA256 of the raw body, with the TopUpNet secret). Unsigned or wrongly signed requests get `401`. Bad payloads get `400`. |

 
FastAPI also serves interactive API docs at `http://localhost:8000/docs`.

## Tests and Coverage

```bash
pytest --cov --cov-report=term
```

Coverage is measured on the `app` package, excluding tests and migrations (see `.coveragerc`). The gate is 70%. Current total: **94%**.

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
- **Design patterns:** [`docs/patterns/adapter-factory.md`](docs/patterns/adapter-factory.md)
- **Prompt log:** [`docs/prompt-log.md`](docs/prompt-log.md)
- **Deployment comparison:** [`docs/deployment-comparison.md`](docs/deployment-comparison.md)
- **Design diagrams** in [`docs/design/`](docs/design/): Use Case, Domain Class, Sequence (Pay a Bill), Sequence (Refund a Failed Payment), Payment State, ER
  
## Team
 
| Name | Role |
|---|---|
|Reem Hussein|Requirements & Use Case|
|Malak Ahmed|Requirements & Documentation|
|Rahma Elkholy|Design Diagrams|
|Sara Hany|Payment State & DevOps|
