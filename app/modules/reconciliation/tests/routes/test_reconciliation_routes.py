"""The Reconciliation API routes (stage 2), for admins only.

  POST /admin/reconciliation/billers/{biller_id}/settlement-files
       ?file_name=...&business_date=YYYY-MM-DD, the CSV as a raw text/csv body
       -> 201 the stored file; 422 a bad file (detail lists every problem) or
          a body that is not UTF-8, 409 a name the biller already sent,
          404 an unknown biller.
  POST /admin/reconciliation/settlement-files/{file_id}/reconcile
       -> 200 the report with its differences; running it again returns the
          same report and writes nothing; 404 an unknown file.
  GET  /admin/reconciliation/settlement-files/{file_id}/report
       -> 200 the report; 404 an unknown file or one not reconciled yet.
Every route: 401 without a token, 403 for any role but Admin.

The rules of reconcile itself are tested in test_reconcile.py; here only that
the routes reach the services, commit, and show the result.
"""

from types import SimpleNamespace

import pytest

from app.modules.reconciliation.tests.conftest import (
    RUN_DATE,
    D,
    count_rows,
    csv_text,
    state_of,
)
from app.modules.reconciliation.tests.routes.support import (
    CSV,
    FILE_NAME,
    caller,
    reconcile_url,
    report_url,
    upload,
    upload_url,
)

FILE_FIELDS = {"id", "biller_id", "file_name", "business_date", "received_at", "line_count"}
REPORT_FIELDS = {
    "id",
    "settlement_file_id",
    "biller_id",
    "file_name",
    "business_date",
    "run_date",
    "generated_at",
    "differences",
}
ONE_LINE = csv_text(("PL-1", "100.00", "SUCCESS"))


@pytest.fixture
def day(make_payment):
    """One payment of each kind the report must show, and the file listing them."""
    matched = make_payment("Completed")
    unknown = make_payment("Unknown")  # listed SUCCESS: completed, no difference
    wrong_amount = make_payment("Completed")
    unlisted = make_payment("Completed")
    content = csv_text(
        (matched.reference, "100.00", "SUCCESS"),
        (unknown.reference, "100.00", "SUCCESS"),
        ("GHOST-1", "100.00", "SUCCESS"),
        (wrong_amount.reference, "99.00", "SUCCESS"),
    )
    return SimpleNamespace(
        unknown=unknown, wrong_amount=wrong_amount, unlisted=unlisted, content=content
    )


def expected_differences(day):
    """In the order reconcile writes them: file lines first, then unlisted payments."""
    return [
        {
            "difference_type": "MissingInPayLink",
            "payment_reference": "GHOST-1",
            "paylink_state": None,
            "settlement_status": "SUCCESS",
            "reviewed": False,
        },
        {
            "difference_type": "StatusMismatch",
            "payment_reference": day.wrong_amount.reference,
            "paylink_state": "Completed",
            "settlement_status": "SUCCESS amount=99.00",
            "reviewed": False,
        },
        {
            "difference_type": "MissingInSettlement",
            "payment_reference": day.unlisted.reference,
            "paylink_state": "Completed",
            "settlement_status": None,
            "reviewed": False,
        },
    ]


def uploaded_file_id(client, world, content):
    response = upload(client, world.biller_id, content)
    assert response.status_code == 201
    return response.json()["id"]


# ---- POST .../billers/{biller_id}/settlement-files ------------------------------------------
def test_upload_stores_and_commits_the_file_and_its_lines(admin_client, session, world):
    content = csv_text(("PL-1", "100.00", "SUCCESS"), ("PL-2", "50.00", "FAILED"))

    response = upload(admin_client, world.biller_id, content)

    assert response.status_code == 201
    body = response.json()
    assert set(body) == FILE_FIELDS
    assert body["biller_id"] == world.biller_id
    assert body["file_name"] == FILE_NAME
    assert body["business_date"] == "2026-12-14"
    assert body["line_count"] == 2
    session.rollback()  # only what the route committed is left
    assert count_rows(session, "settlement_files", id=body["id"]) == 1
    assert count_rows(session, "settlement_lines", settlement_file_id=body["id"]) == 2


def test_upload_accepts_the_byte_order_mark_excel_writes(admin_client, world):
    content = ("﻿" + ONE_LINE).encode("utf-8")

    response = upload(admin_client, world.biller_id, content)

    assert response.status_code == 201
    assert response.json()["line_count"] == 1


def test_upload_of_a_bad_file_gives_422_with_every_problem_and_stores_nothing(
    admin_client, session, world
):
    content = csv_text(("PL-1", "100", "SUCCESS"), ("PL-2", "50.00", "PAID"))

    response = upload(admin_client, world.biller_id, content)

    assert response.status_code == 422
    assert response.json()["detail"] == [
        "line 2: amount '100' must be digits with exactly 2 decimals, e.g. 350.00",
        "line 3: status 'PAID' must be SUCCESS or FAILED",
    ]
    assert count_rows(session, "settlement_files") == 0


def test_upload_of_a_body_that_is_not_utf8_gives_422(admin_client, session, world):
    content = "payment_reference,amount,status\nPL-é,1.00,SUCCESS\n".encode("latin-1")

    response = upload(admin_client, world.biller_id, content)

    assert response.status_code == 422
    assert response.json()["detail"] == ["the file is not UTF-8 text"]
    assert count_rows(session, "settlement_files") == 0


def test_upload_of_a_name_the_biller_already_sent_gives_409_and_keeps_the_first(
    admin_client, session, world
):
    first = upload(admin_client, world.biller_id, ONE_LINE)
    second = upload(admin_client, world.biller_id, csv_text(("PL-1", "999.00", "SUCCESS")))

    assert first.status_code == 201
    assert second.status_code == 409
    assert count_rows(session, "settlement_files", biller_id=world.biller_id) == 1
    assert count_rows(
        session, "settlement_lines", settlement_file_id=first.json()["id"], amount=D("100.00")
    ) == 1


def test_upload_for_an_unknown_biller_gives_404_and_stores_nothing(admin_client, session):
    response = upload(admin_client, 999_999, ONE_LINE)

    assert response.status_code == 404
    assert response.json()["detail"] == "Biller not found"
    assert count_rows(session, "settlement_files") == 0


@pytest.mark.parametrize(
    "params",
    [
        {"file_name": FILE_NAME},
        {"business_date": "2026-12-14"},
        {"file_name": FILE_NAME, "business_date": "14/12/2026"},
    ],
    ids=["no-business-date", "no-file-name", "bad-date"],
)
def test_upload_without_a_valid_file_name_and_business_date_gives_422(
    admin_client, session, world, params
):
    response = admin_client.post(
        upload_url(world.biller_id), params=params, content=ONE_LINE, headers=CSV
    )

    assert response.status_code == 422
    assert count_rows(session, "settlement_files") == 0


# ---- POST .../settlement-files/{file_id}/reconcile -------------------------------------------
def test_reconcile_returns_the_report_with_the_three_kinds_of_differences(
    admin_client, world, day
):
    file_id = uploaded_file_id(admin_client, world, day.content)

    response = admin_client.post(reconcile_url(file_id))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == REPORT_FIELDS
    assert body["settlement_file_id"] == file_id
    assert body["biller_id"] == world.biller_id
    assert body["file_name"] == FILE_NAME
    assert body["business_date"] == "2026-12-14"
    assert body["run_date"] == RUN_DATE.isoformat()
    assert body["differences"] == expected_differences(day)


def test_reconcile_commits_the_report_and_the_resolved_payments(
    admin_client, session, world, day
):
    file_id = uploaded_file_id(admin_client, world, day.content)

    admin_client.post(reconcile_url(file_id))

    session.rollback()  # only what the route committed is left
    assert count_rows(session, "reconciliation_reports", settlement_file_id=file_id) == 1
    assert count_rows(session, "reconciliation_differences") == 3
    assert state_of(session, day.unknown.id) == "Completed"


def test_reconciling_again_returns_the_same_report_and_writes_nothing(
    admin_client, session, world, day
):
    file_id = uploaded_file_id(admin_client, world, day.content)

    first = admin_client.post(reconcile_url(file_id))
    second = admin_client.post(reconcile_url(file_id))

    assert second.status_code == 200
    assert second.json() == first.json()
    assert count_rows(session, "reconciliation_reports") == 1
    assert count_rows(session, "reconciliation_differences") == 3


def test_reconcile_of_an_unknown_file_gives_404(admin_client):
    response = admin_client.post(reconcile_url(999_999))

    assert response.status_code == 404
    assert response.json()["detail"] == "Settlement file not found"


# ---- GET .../settlement-files/{file_id}/report -----------------------------------------------
def test_report_shows_what_the_run_returned(admin_client, world, day):
    file_id = uploaded_file_id(admin_client, world, day.content)
    run = admin_client.post(reconcile_url(file_id))

    response = admin_client.get(report_url(file_id))

    assert response.status_code == 200
    assert response.json() == run.json()


def test_report_of_a_file_not_reconciled_yet_gives_404(admin_client, world):
    file_id = uploaded_file_id(admin_client, world, ONE_LINE)

    response = admin_client.get(report_url(file_id))

    assert response.status_code == 404
    assert response.json()["detail"] == "Settlement file has not been reconciled yet"


def test_report_of_an_unknown_file_gives_404(admin_client):
    response = admin_client.get(report_url(999_999))

    assert response.status_code == 404
    assert response.json()["detail"] == "Settlement file not found"


# ---- access ----------------------------------------------------------------------------------
ADMIN_ROUTES = [
    ("POST", upload_url(1)),
    ("POST", reconcile_url(1)),
    ("GET", report_url(1)),
]


def call(client, method, path):
    return client.request(
        method,
        path,
        params={"file_name": FILE_NAME, "business_date": "2026-12-14"},
        content=ONE_LINE,
        headers=CSV,
    )


@pytest.mark.parametrize("method, path", ADMIN_ROUTES)
@pytest.mark.parametrize("role", ["Customer", "Agent", "SupportEmployee"])
def test_other_roles_get_403(make_client, method, path, role):
    response = call(make_client(caller(role)), method, path)

    assert response.status_code == 403


@pytest.mark.parametrize("method, path", ADMIN_ROUTES)
def test_without_a_token_gives_401(make_client, method, path):
    response = call(make_client(), method, path)  # no caller: real authentication

    assert response.status_code == 401


def test_a_customer_cannot_upload_a_file(make_client, session, world):
    response = upload(make_client(caller("Customer")), world.biller_id, ONE_LINE)

    assert response.status_code == 403
    assert count_rows(session, "settlement_files") == 0


def test_main_includes_the_reconciliation_routes():
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/admin/reconciliation/billers/{biller_id}/settlement-files" in paths
    assert "/admin/reconciliation/settlement-files/{file_id}/reconcile" in paths
    assert "/admin/reconciliation/settlement-files/{file_id}/report" in paths
