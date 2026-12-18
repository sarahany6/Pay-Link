"""The reconciliation admin actions write an audit record (FR-25).

Upload and reconcile have no reason field, so the why is a fixed text. The
audit record is stored in the same commit as the change; a refused upload
stores nothing and audits nothing.
"""

from sqlalchemy import text

from app.modules.reconciliation.tests.conftest import count_rows, csv_text
from app.modules.reconciliation.tests.routes.support import reconcile_url, upload

UPLOAD_ACTION = "AdminUploadSettlementFile"
RECONCILE_ACTION = "AdminReconcileSettlementFile"
ONE_LINE = csv_text(("PL-1", "100.00", "SUCCESS"))


def audit_rows(session, action):
    """(who, why, performed_by_user_id, payment_id) of every record with this action."""
    return session.execute(
        text(
            "SELECT who, why, performed_by_user_id, payment_id "
            "FROM audit_records WHERE action = :action ORDER BY id"
        ),
        {"action": action},
    ).all()


def test_upload_writes_one_audit_record_for_the_admin(
    admin_client, session, world, admin_id
):
    response = upload(admin_client, world.biller_id, ONE_LINE)

    assert response.status_code == 201
    assert audit_rows(session, UPLOAD_ACTION) == [
        (f"admin:{admin_id}", "settlement file uploaded", admin_id, None)
    ]


def test_reconcile_writes_one_audit_record_for_the_admin(
    admin_client, session, world, admin_id
):
    file_id = upload(admin_client, world.biller_id, ONE_LINE).json()["id"]

    response = admin_client.post(reconcile_url(file_id))

    assert response.status_code == 200
    assert audit_rows(session, RECONCILE_ACTION) == [
        (f"admin:{admin_id}", "settlement reconciled", admin_id, None)
    ]


def test_a_refused_upload_writes_no_audit_record(admin_client, session, world):
    bad_file = csv_text(("PL-1", "100", "PAID"))

    response = upload(admin_client, world.biller_id, bad_file)

    assert response.status_code == 422
    assert count_rows(session, "audit_records", action=UPLOAD_ACTION) == 0
