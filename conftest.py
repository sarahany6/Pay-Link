"""Settings for every test run (pytest loads this file first, from the repo root).

The background scheduler is switched off: a test that starts the app with
`with TestClient(app)` runs its lifespan, and the scheduler must not start
working on the test database (or any other) behind the test's back. The
scheduler's own logic is tested directly (tests/unit/test_scheduler.py and the
payment_processing requery tests).
"""

import os

os.environ["PAYLINK_SCHEDULER_ENABLED"] = "0"
