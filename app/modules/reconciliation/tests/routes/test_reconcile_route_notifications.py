"""POST /admin/reconciliation/settlement-files/{file_id}/reconcile notifies the
customers of the payments it completed or failed, after its commit.

on_outcome comes from the get_on_outcome dependency (the same one the pay
route and the TopUpNet callbacks use); the test client records it in
`route_outcomes` (see conftest.py).
"""

from app.modules.reconciliation.tests.conftest import csv_text, state_of
from app.modules.reconciliation.tests.routes.support import reconcile_url, upload


def test_reconcile_notifies_each_resolved_payment_once_after_the_commit(
    admin_client, session, world, make_payment, route_outcomes
):
    unknown = make_payment("Unknown")
    matched = make_payment("Completed")
    content = csv_text(
        (unknown.reference, "100.00", "SUCCESS"),
        (matched.reference, "100.00", "SUCCESS"),
    )
    file_id = upload(admin_client, world.biller_id, content).json()["id"]

    first = admin_client.post(reconcile_url(file_id))
    again = admin_client.post(reconcile_url(file_id))  # same report, nothing resolved

    assert first.status_code == again.status_code == 200
    assert [(o.reference, o.state) for o in route_outcomes] == [
        (unknown.reference, "Completed")
    ]
    session.rollback()  # only what the route committed is left
    assert state_of(session, unknown.id) == "Completed"


def test_reconciliation_routes_use_the_payment_notifications():
    from app.modules.payment_processing.routes import dependencies as payments
    from app.modules.reconciliation.routes import dependencies as reconciliation

    assert reconciliation.get_on_outcome() is payments.get_on_outcome()
