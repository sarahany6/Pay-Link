"""commission_amounts_for_payments: the commission of each payment, for the
admin daily totals.

{payment_id: amount} for the payments that have a commission; a payment
without one is absent (the caller adds 0.00). No ids gives {} without a query.
"""

from datetime import UTC, datetime
from decimal import Decimal

from app.modules.fees_commissions import commission_amounts_for_payments, record_commission

CREDITED_AT = datetime(2026, 12, 15, 12, 30, tzinfo=UTC)


def test_gives_the_commission_of_each_payment_that_has_one(
    session, agent_payment, make_agent_payment
):
    record_commission(
        session,
        payment_id=agent_payment.payment_id,
        agent_id=agent_payment.agent_id,
        ledger_entry_id=agent_payment.ledger_entry_id,
        amount=Decimal("1.00"),
        credited_at=CREDITED_AT,
    )
    without_commission = make_agent_payment()

    amounts = commission_amounts_for_payments(
        session, [agent_payment.payment_id, without_commission]
    )

    assert amounts == {agent_payment.payment_id: Decimal("1.00")}
    assert str(amounts[agent_payment.payment_id]) == "1.00"


def test_no_payment_ids_gives_an_empty_dict(session):
    assert commission_amounts_for_payments(session, []) == {}
