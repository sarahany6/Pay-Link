"""The demo users test reuses the database fixtures of the payment tests.

Same idea as tests/hardcases/conftest.py: engine and session come from
app/modules/payment_processing/tests/conftest.py (TEST_DATABASE_URL,
a transaction that is rolled back after each test).
"""

from app.modules.payment_processing.tests.conftest import engine, session  # noqa: F401
