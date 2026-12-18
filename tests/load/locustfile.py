"""Load test for POST /payments (NFR-02 performance, NFR-03 biller outage).

Run it from the repository root, outside Docker (pip install locust):

    LOAD_MIX=electroco:1 locust -f tests/load/locustfile.py --headless \
        -H http://localhost:8000 -u 100 -r 100 --run-time 60s

Each simulated user sends one payment per second, so -u is the target rate in
payments per second. Settings (environment variables):

    LOAD_USERS_FILE  customers made by scripts/load/prepare_load_data.py
    LOAD_MIX         biller weights, e.g. electroco:7,aquaco:2,topupnet:1
    LOAD_WALLETS     use only the first N customers (few = shared wallets)
    LOAD_LABEL       name of this run in tests/load/results/<label>.json

Rejected, Failed and Unknown payments are valid answers, not request errors.
They are counted by state, so received requests are never reported as
successful payments. Only 5xx answers and timeouts count as errors.
"""

import itertools
import json
import os
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from locust import FastHttpUser, constant_throughput, events, task

USERS_FILE = os.getenv("LOAD_USERS_FILE", "tests/load/users.json")
LABEL = os.getenv("LOAD_LABEL", "run")
MIX = os.getenv("LOAD_MIX", "electroco:1")
WALLET_LIMIT = int(os.getenv("LOAD_WALLETS", "0"))

# The seed data creates the services in this order.
SERVICES = {
    "electroco": (1, {"meter_number": "123456"}),
    "aquaco": (2, {"account_number": "ACC-1"}),
    "topupnet": (3, {"phone_number": "01012345678"}),
}

customers: list[dict] = []
totals: dict[str, str] = {}
choices: list[str] = []
next_customer = None
next_biller = None
by_outcome: dict[str, Counter] = defaultdict(Counter)
started_at = 0.0


@events.test_start.add_listener
def prepare(environment, **_kwargs):
    global customers, next_customer, next_biller, started_at
    customers = json.loads(Path(USERS_FILE).read_text())["users"]
    if WALLET_LIMIT:
        customers = customers[:WALLET_LIMIT]
    next_customer = itertools.cycle(customers)
    for part in MIX.split(","):
        name, weight = part.split(":")
        choices.extend([name] * int(weight))
    next_biller = itertools.cycle(choices)
    # One inquiry per biller gives the total the payments must expect.
    import urllib.request

    for name in set(choices):
        service_id, inputs = SERVICES[name]
        request = urllib.request.Request(
            f"{environment.host}/payments/inquiry",
            data=json.dumps({"biller_service_id": service_id, "customer_inputs": inputs}).encode(),
            headers={
                "Authorization": f"Bearer {customers[0]['token']}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as reply:
            totals[name] = json.load(reply)["total"]
    started_at = time.time()


class Payer(FastHttpUser):
    wait_time = constant_throughput(1)

    @task
    def pay(self):
        customer = next(next_customer)
        biller = next(next_biller)
        service_id, inputs = SERVICES[biller]
        body = {
            "biller_service_id": service_id,
            "customer_inputs": inputs,
            "idempotency_key": str(uuid.uuid4()),
            "expected_total": totals[biller],
        }
        with self.client.post(
            "/payments",
            json=body,
            headers={"Authorization": f"Bearer {customer['token']}"},
            name=f"POST /payments [{biller}]",
            catch_response=True,
            timeout=40,
        ) as reply:
            state = "NoAnswer"
            if reply.status_code in (201, 202, 422):
                try:
                    state = reply.json()["state"]
                except (ValueError, KeyError, TypeError):
                    state = "Unreadable"
            elif reply.status_code:
                state = f"HTTP {reply.status_code}"
            by_outcome[biller][state] += 1
            if state.startswith("HTTP 5") or state in ("NoAnswer", "Unreadable"):
                reply.failure(state)
            else:
                reply.success()


@events.quitting.add_listener
def report(environment, **_kwargs):
    seconds = max(time.time() - started_at, 1)
    stats = environment.stats
    per_biller = {}
    for name in sorted(by_outcome):
        entry = stats.get(f"POST /payments [{name}]", "POST")
        per_biller[name] = {
            "outcomes": dict(by_outcome[name]),
            "requests": entry.num_requests,
            "errors": entry.num_failures,
            "avg_ms": round(entry.avg_response_time),
            "p95_ms": entry.get_response_time_percentile(0.95),
        }
    total = stats.total
    received = total.num_requests
    outcomes = sum(by_outcome.values(), Counter())
    result = {
        "label": LABEL,
        "mix": MIX,
        "wallets": len(customers),
        "seconds": round(seconds, 1),
        "requests_received": received,
        "received_per_second": round(received / seconds, 1),
        "completed": outcomes["Completed"],
        "completed_per_second": round(outcomes["Completed"] / seconds, 1),
        "outcomes": dict(outcomes),
        "error_rate_percent": round(100 * total.num_failures / max(received, 1), 2),
        "avg_ms": round(total.avg_response_time),
        "p95_ms": total.get_response_time_percentile(0.95),
        "per_biller": per_biller,
    }
    folder = Path("tests/load/results")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{LABEL}.json").write_text(json.dumps(result, indent=2))
    print("\n=== LOAD RESULT ===")
    print(json.dumps(result, indent=2))
