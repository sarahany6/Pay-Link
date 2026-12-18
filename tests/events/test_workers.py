"""What each worker does with its event."""

from decimal import Decimal

from app import worker
from app.shared.events import PaymentFailed, SettlementFileReceived


def test_the_notification_worker_passes_the_failure_reason_on():
    heard = []

    class Publisher:
        def publish(self, event):
            heard.append(event)

    handle = worker.notification_handler(Publisher())
    handle(None, PaymentFailed(1, "PL-1", 2, Decimal("350.00"), "refused"))

    assert [(e.outcome, e.reason) for e in heard] == [("Failed", "refused")]


def test_reconciliation_announces_only_after_the_commit(monkeypatch):
    def fake_reconcile(session, file_id, *, resolved):
        resolved.append(f"outcome of file {file_id}")

    monkeypatch.setattr(worker, "reconcile", fake_reconcile)
    told = []
    handle = worker.reconciliation_handler(told.append)

    after_commit = handle(None, SettlementFileReceived(7))

    assert told == []
    after_commit()
    assert told == ["outcome of file 7"]
