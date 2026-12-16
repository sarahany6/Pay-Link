"""Payment API: bill inquiry, pay a bill, read one payment.

The routes only translate HTTP to the pay-a-bill flow (pay_flow.py) and back;
all the payment rules live in the flow.

Sessions. get_current_user loads the user with the request's get_db session,
which leaves that session inside a transaction. Every route reads the user's
id and role, then ends that transaction (_caller), so no connection is held
while the biller is called. The routes' own reads use short sessions from the
session factory, closed before the biller call.

Status codes: 201 Completed, 202 still being processed (Unknown, or sent and
waiting for the biller's callback), 422 Rejected or Failed (the body is the
payment with its reason), 409 the bill changed, 503 the biller cannot be
reached, 404 no such payment (or not yours), 401 no token, 403 wrong role.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.accounts_wallet import User
from app.modules.payment_processing.exceptions import (
    BillInquiryUnavailable,
    PaymentRequestInvalid,
)
from app.modules.payment_processing.models import Payment
from app.modules.payment_processing.pay_flow import (
    AdapterFactory,
    BillInquiry,
    FraudCheck,
    OnOutcome,
    inquire_bill,
    pay_bill,
)
from app.modules.payment_processing.repository import PaymentRepository
from app.modules.payment_processing.routes.dependencies import (
    get_adapter_factory,
    get_fraud_check,
    get_on_outcome,
    get_session_factory,
    get_today,
)
from app.modules.payment_processing.schemas.payment import (
    InquiryRequest,
    InquiryResponse,
    PaymentResponse,
    PayRequest,
    PayResponse,
)
from app.shared.auth.dependencies import get_current_user
from app.shared.database.dependencies import get_db

router = APIRouter(prefix="/payments", tags=["Payments"])

DBSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
SessionFactory = Annotated[Callable[[], Session], Depends(get_session_factory)]
Adapters = Annotated[AdapterFactory, Depends(get_adapter_factory)]
FraudChecker = Annotated[FraudCheck, Depends(get_fraud_check)]
Notifier = Annotated[OnOutcome, Depends(get_on_outcome)]
Today = Annotated[date, Depends(get_today)]
Reference = Annotated[str, Path(min_length=1, max_length=40, description="The payment reference.")]

CUSTOMER = "Customer"
AGENT = "Agent"

PROCESSING = "Your payment is being processed"
COMPLETED = "Your payment was completed"
REJECTED = "Your payment was rejected"
REFUSED = "The biller refused the payment; the money was returned to the wallet"

NOT_ALLOWED = "Only customers and agents can use payments"
NOT_FOUND = "Payment not found"
CUSTOMER_NOT_FOUND = "Customer not found"
AGENT_NEEDS_CUSTOMER = "An agent must send the customer_id of the customer they pay for"
CUSTOMER_PAYS_SELF = "A customer pays for themselves; do not send customer_id"
PRICE_CHANGED = "The bill total is now {} EGP, not {} EGP; inquire again and confirm the new total"

# A state not listed here (e.g. SentToBiller) is still being processed: 202.
STATUS_OF_STATE = {
    "Completed": status.HTTP_201_CREATED,
    "Rejected": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "Failed": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "Refunded": status.HTTP_422_UNPROCESSABLE_CONTENT,  # Failed, then the hold was released
}
MESSAGE_OF_STATE = {
    "Completed": COMPLETED,
    "Rejected": REJECTED,
    "Failed": REFUSED,
    "Refunded": REFUSED,
}

UNAUTHENTICATED = {401: {"description": "No valid token."}}
WRONG_ROLE = {403: {"description": "Only customers and agents may call this."}}


# ---- helpers ------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Caller:
    user_id: int
    role: str


def _caller(db: Session, user: User) -> _Caller:
    """Who is calling. Ends the get_db session's transaction (opened by the
    authentication), so no connection stays in a transaction during the biller
    call. The id and role are read first: after the rollback the user object
    is expired and reading it would open a new transaction."""
    caller = _Caller(user_id=user.id, role=user.role)
    db.rollback()
    if caller.role not in (CUSTOMER, AGENT):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ALLOWED)
    return caller


def _payer(session_factory: Callable[[], Session], caller: _Caller, customer_id: int | None) -> int:
    """The customer whose wallet pays: the caller, or the customer an agent names."""
    if caller.role == CUSTOMER:
        if customer_id is not None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, CUSTOMER_PAYS_SELF)
        return caller.user_id
    if customer_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, AGENT_NEEDS_CUSTOMER)
    with session_factory() as session:
        found = session.scalar(
            select(User.id).where(User.id == customer_id, User.role == CUSTOMER)
        )
    if found is None:  # the fraud check would fail with an error for a non-customer
        raise HTTPException(status.HTTP_404_NOT_FOUND, CUSTOMER_NOT_FOUND)
    return customer_id


def _inquire(
    session_factory: Callable[[], Session],
    body: InquiryRequest,
    today: date,
    get_adapter: AdapterFactory,
) -> BillInquiry:
    """inquire_bill in its own short session; its two errors become 422 and 503."""
    try:
        with session_factory() as session:
            return inquire_bill(
                session,
                biller_service_id=body.biller_service_id,
                customer_inputs=body.customer_inputs,
                today=today,
                get_adapter=get_adapter,
            )
    except PaymentRequestInvalid as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except BillInquiryUnavailable as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error


def _read_payment(
    session_factory: Callable[[], Session],
    find: Callable[[PaymentRepository], Payment | None],
) -> Payment | None:
    """One payment, read in a short session (its columns stay readable after)."""
    with session_factory() as session:
        return find(PaymentRepository(session))


def _response_of(payment: Payment) -> PaymentResponse:
    return PaymentResponse(
        reference=payment.reference,
        state=payment.state,
        status_reason=payment.status_reason,
        bill_amount=payment.bill_amount,
        fee=payment.fee,
        total=payment.bill_amount + payment.fee,
        biller_reference=payment.biller_reference,
        agent_id=payment.agent_id,
        created_at=payment.created_at,
        message=MESSAGE_OF_STATE.get(payment.state, PROCESSING),
    )


def _pay_answer(payment: Payment, created: bool, response: Response) -> PayResponse:
    """The pay route's answer: its status code comes from the payment's state."""
    response.status_code = STATUS_OF_STATE.get(payment.state, status.HTTP_202_ACCEPTED)
    return PayResponse(**_response_of(payment).model_dump(), created=created)


# ---- routes -------------------------------------------------------------------------------
@router.post(
    "/inquiry",
    response_model=InquiryResponse,
    summary="Look up a bill and its fee",
    responses={
        **UNAUTHENTICATED,
        **WRONG_ROLE,
        422: {"description": "Unknown or unavailable service, or a missing input."},
        503: {"description": "The biller cannot be reached; try again later."},
    },
)
def inquire(
    body: InquiryRequest,
    db: DBSession,
    user: CurrentUser,
    session_factory: SessionFactory,
    get_adapter: Adapters,
    today: Today,
) -> InquiryResponse:
    """Ask the biller for the bill amount and add PayLink's fee.

    Nothing is created or held. Show the total to the customer; to pay, send
    it back as expected_total.
    """
    _caller(db, user)
    inquiry = _inquire(session_factory, body, today, get_adapter)
    return InquiryResponse(
        biller_service_id=inquiry.biller_service_id,
        bill_amount=inquiry.bill_amount,
        fee=inquiry.fee,
        total=inquiry.total,
    )


@router.post(
    "",
    response_model=PayResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Pay a bill",
    responses={
        202: {"model": PayResponse, "description": "Being processed (Unknown or pending)."},
        **UNAUTHENTICATED,
        **WRONG_ROLE,
        404: {"description": "An agent named a customer that does not exist."},
        409: {"description": "The bill total changed since the inquiry."},
        422: {
            "description": "Rejected or Failed (the body is the payment with its "
            "reason), or an invalid request."
        },
        503: {"description": "The biller cannot be reached for the inquiry."},
    },
)
def pay(
    body: PayRequest,
    response: Response,
    db: DBSession,
    user: CurrentUser,
    session_factory: SessionFactory,
    get_adapter: Adapters,
    fraud_check: FraudChecker,
    on_outcome: Notifier,
    today: Today,
) -> PayResponse:
    """Pay a bill once per idempotency key.

    A customer pays from their own wallet. An agent pays for a customer
    (customer_id) from that customer's wallet and earns the commission. The
    amount is asked from the biller again here; if the total is not
    expected_total the answer is 409. Sending the same key again returns the
    first payment as it is now (created false) without paying again.
    """
    caller = _caller(db, user)
    customer_id = _payer(session_factory, caller, body.customer_id)

    # The key first: after paying, the biller may show a different bill, and a
    # retry must still get the first payment, not a 409.
    first = _read_payment(
        session_factory, lambda repo: repo.get_by_key(customer_id, body.idempotency_key)
    )
    if first is not None:
        return _pay_answer(first, False, response)

    inquiry = _inquire(session_factory, body, today, get_adapter)
    if inquiry.total != body.expected_total:
        raise HTTPException(
            status.HTTP_409_CONFLICT, PRICE_CHANGED.format(inquiry.total, body.expected_total)
        )
    try:
        outcome, created = pay_bill(
            session_factory,
            inquiry=inquiry,
            customer_id=customer_id,
            idempotency_key=body.idempotency_key,
            agent_id=caller.user_id if caller.role == AGENT else None,
            get_adapter=get_adapter,
            fraud_check=fraud_check,
            on_outcome=on_outcome,
        )
    except PaymentRequestInvalid as error:  # the service was switched off just now
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error

    payment = _read_payment(
        session_factory, lambda repo: repo.get_by_reference(outcome.reference)
    )
    return _pay_answer(payment, created, response)


@router.get(
    "/{reference}",
    response_model=PaymentResponse,
    summary="Read one of your payments",
    responses={
        **UNAUTHENTICATED,
        **WRONG_ROLE,
        404: {"description": "No such payment, or it is not yours."},
    },
)
def get_payment(
    reference: Reference,
    db: DBSession,
    user: CurrentUser,
    session_factory: SessionFactory,
) -> PaymentResponse:
    """A customer reads their own payment; an agent reads a payment they made.

    Someone else's payment gets the same 404 as an unknown reference, so the
    answer never tells that the payment exists.
    """
    caller = _caller(db, user)
    payment = _read_payment(session_factory, lambda repo: repo.get_by_reference(reference))
    owner = None
    if payment is not None:
        owner = payment.customer_id if caller.role == CUSTOMER else payment.agent_id
    if owner != caller.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
    return _response_of(payment)
