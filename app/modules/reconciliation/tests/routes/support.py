"""Shared helpers for the reconciliation API route tests: the callers, the
URLs and the upload call. The fixtures that use them are in conftest.py; the
world, make_payment and the plain-SQL helpers come from the module's
tests/conftest.py.
"""

from itertools import count
from types import SimpleNamespace

from app.modules.reconciliation.tests.conftest import BUSINESS_DATE

FILE_NAME = "electroco_settlement_20261214.csv"
CSV = {"Content-Type": "text/csv"}

_user_ids = count(1)


def caller(role):
    """Stands in for the logged-in user. require_role reads only .role, so no
    users row is needed (and no other module's model is imported)."""
    return SimpleNamespace(id=next(_user_ids), role=role, status="Active")


def upload_url(biller_id):
    return f"/admin/reconciliation/billers/{biller_id}/settlement-files"


def reconcile_url(file_id):
    return f"/admin/reconciliation/settlement-files/{file_id}/reconcile"


def report_url(file_id):
    return f"/admin/reconciliation/settlement-files/{file_id}/report"


def upload(client, biller_id, content, *, file_name=FILE_NAME, business_date=BUSINESS_DATE):
    """POST the CSV (str or bytes) as the raw text/csv request body."""
    return client.post(
        upload_url(biller_id),
        params={"file_name": file_name, "business_date": business_date.isoformat()},
        content=content,
        headers=CSV,
    )
