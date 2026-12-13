"""Mock AquaCo: XML, slow (2 to 4 s), different error codes."""

import asyncio
import random
import xml.etree.ElementTree as ET
from decimal import Decimal

from fastapi import FastAPI, Request
from fastapi.responses import Response

app = FastAPI(title="Mock AquaCo")
state = {"mode": "ok", "delay": None}  # None = random 2 to 4 seconds
payments = {}
BILL_DUE = Decimal("100.00")


def xml_response(body: str, status_code: int = 200) -> Response:
    return Response(content=body, media_type="application/xml",
                    status_code=status_code)


def payment_response(status: str, code: str = "", ref: str = "") -> str:
    return (f"<PaymentResponse><Status>{status}</Status>"
            f"<Code>{code}</Code><Ref>{ref}</Ref></PaymentResponse>")


@app.post("/admin/mode")
def set_mode(body: dict):
    state.update(body)
    return state


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/bills/{account}")
def inquiry(account: str):
    return xml_response(
        f"<BillResponse><Account>{account}</Account>"
        f"<AmountDue>{BILL_DUE}</AmountDue></BillResponse>")


@app.post("/payments")
async def pay(request: Request):
    delay = state["delay"]
    if delay is None:
        delay = random.uniform(2, 4)
    await asyncio.sleep(delay)

    root = ET.fromstring(await request.body())
    ref = root.findtext("Reference")
    amount = Decimal(root.findtext("Amount"))

    if state["mode"] == "fail":
        return xml_response("<error/>", status_code=500)
    if state["mode"] == "refuse":
        payments[ref] = "FAILED"
        return xml_response(payment_response("ERROR", "AQ-01"))
    if amount > BILL_DUE:
        payments[ref] = "FAILED"
        return xml_response(payment_response("ERROR", "AQ-07"))
    payments[ref] = "SUCCESS"
    return xml_response(payment_response("OK", "", f"AQ-{ref}"))


@app.get("/payments/{ref}")
def status(ref: str):
    return xml_response(
        f"<StatusResponse><Status>{payments.get(ref, 'NOT_FOUND')}"
        f"</Status></StatusResponse>")
