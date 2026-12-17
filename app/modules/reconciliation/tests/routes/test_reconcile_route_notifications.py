"""POST /admin/reconciliation/settlement-files/{file_id}/reconcile notifies the
customers of the payments it completed or failed, after its commit.

on_outcome comes from the get_on_outcome dependency, which reads the shared
notifier app/main.py stores in app.state.on_outcome; the test client records
it in `route_outcomes` instead (see conftest.py).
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


def test_main_gives_the_reconciliation_routes_the_shared_notifier():
    from app.main import app
    from app.modules.payment_processing.routes.dependencies import get_on_outcome

    assert app.state.on_outcome is get_on_outcome()


def test_an_app_without_a_notifier_notifies_nobody():
    from types import SimpleNamespace

    from starlette.datastructures import State

    from app.modules.reconciliation.routes.dependencies import get_on_outcome

    request = SimpleNamespace(app=SimpleNamespace(state=State()))
    notify = get_on_outcome(request)

    assert notify(object()) is None
