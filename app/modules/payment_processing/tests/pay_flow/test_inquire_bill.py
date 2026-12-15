"""inquire_bill: step 1 of the Pay a Bill sequence diagram.

The bill is looked up live through the biller's adapter and the fee is quoted
by Fees and Commissions. A failed inquiry ends the flow: no Payment is created.
"""

import dataclasses
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.modules.payment_processing import (
    BillInquiry,
    BillInquiryUnavailable,
    Payment,
    PaymentRequestInvalid,
    inquire_bill,
)
from app.modules.payment_processing.tests.pay_flow.support import BILL, METER, add_service

D = Decimal
TODAY = date(2026, 12, 15)


def payments_count(session):
    return session.scalar(select(func.count()).select_from(Payment))


def inquire(session, service_id, get_adapter, inputs=None):
    return inquire_bill(
        session,
        biller_service_id=service_id,
        customer_inputs={"meter_number": METER} if inputs is None else inputs,
        today=TODAY,
        get_adapter=get_adapter,
    )


def test_inquiry_returns_amount_fee_and_total(
    session, meter_service, fake_biller, get_fake_adapter, adapter_keys
):
    inquiry = inquire(session, meter_service.id, get_fake_adapter)

    assert isinstance(inquiry, BillInquiry)
    assert inquiry.biller_service_id == meter_service.id
    assert inquiry.account_number == METER
    assert inquiry.bill_amount == BILL
    assert inquiry.fee == D("2.50")
    assert inquiry.total == D("352.50")  # US-8
    assert adapter_keys == ["electroco"]  # the biller's integration_key
    assert fake_biller.inquiries == [METER]


def test_inquiry_is_frozen(session, meter_service, get_fake_adapter):
    inquiry = inquire(session, meter_service.id, get_fake_adapter)

    with pytest.raises(dataclasses.FrozenInstanceError):
        inquiry.bill_amount = D("1.00")


def test_inquiry_creates_no_payment(session, meter_service, get_fake_adapter):
    inquire(session, meter_service.id, get_fake_adapter)

    assert payments_count(session) == 0


def test_unreachable_biller_raises_and_creates_no_payment(
    session, meter_service, fake_biller, get_fake_adapter
):
    fake_biller.unreachable = True

    with pytest.raises(BillInquiryUnavailable):
        inquire(session, meter_service.id, get_fake_adapter)
    assert payments_count(session) == 0


@pytest.mark.parametrize("inputs", [{}, {"meter_number": ""}, {"meter_number": "   "}])
def test_missing_required_field_is_refused_before_the_biller_is_asked(
    session, meter_service, fake_biller, get_fake_adapter, inputs
):
    with pytest.raises(PaymentRequestInvalid, match="missing required field: meter_number"):
        inquire(session, meter_service.id, get_fake_adapter, inputs)
    assert fake_biller.inquiries == []


def test_the_first_required_field_is_the_account_number(session, fake_biller, get_fake_adapter):
    service = add_service(session, required_fields=("meter_number", "governorate"))

    inquiry = inquire(
        session,
        service.id,
        get_fake_adapter,
        {"governorate": "Cairo", "meter_number": METER},
    )

    assert inquiry.account_number == METER
    assert fake_biller.inquiries == [METER]


def test_service_without_required_fields_cannot_be_inquired(
    session, fake_biller, get_fake_adapter
):
    """AquaCo's seed has required_fields [] today: there is no account number to send."""
    service = add_service(
        session, biller_name="AquaCo", integration_key="aquaco", required_fields=()
    )

    with pytest.raises(PaymentRequestInvalid, match="service has no account number field"):
        inquire(session, service.id, get_fake_adapter, {"account_number": "W-1"})
    assert fake_biller.inquiries == []


def test_unknown_service_is_not_available(session, get_fake_adapter, fake_biller):
    with pytest.raises(PaymentRequestInvalid, match="service is not available"):
        inquire(session, 999_999, get_fake_adapter)
    assert fake_biller.inquiries == []


def test_disabled_service_is_not_available(session, meter_service, get_fake_adapter, fake_biller):
    meter_service.is_active = False
    session.flush()

    with pytest.raises(PaymentRequestInvalid, match="service is not available"):
        inquire(session, meter_service.id, get_fake_adapter)
    assert fake_biller.inquiries == []


def test_disabled_biller_is_not_available(session, meter_service, get_fake_adapter, fake_biller):
    meter_service.biller.is_active = False
    session.flush()

    with pytest.raises(PaymentRequestInvalid, match="service is not available"):
        inquire(session, meter_service.id, get_fake_adapter)
    assert fake_biller.inquiries == []
