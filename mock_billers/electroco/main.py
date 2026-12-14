"""Mock ElectroCo: JSON over REST.

v1 endpoints: /bills, /payments (used by inquiry and status checks).
v2 endpoint: /v2/payments (piasters, requests must carry a valid HMAC).
"""

import asyncio
import hashlib
import hmac
import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="Mock ElectroCo")
state = {"mode": "ok", "delay": 0.0}
payments = {}
SECRET = os.getenv("ELECTROCO_SECRET", "")


@app.post("/admin/mode")
def set_mode(body: dict):
    state.update(body)
    return state


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/bills/{account}")
def inquiry(account: str):
    return {"account": account, "amount_due": "150.00"}


@app.post("/payments")
async def pay(body: dict):
    if state["delay"]:
        await asyncio.sleep(state["delay"])
    ref = body["reference"]
    if state["mode"] == "fail":
        return JSONResponse({"error": "internal"}, status_code=500)
    if state["mode"] == "refuse":
        payments[ref] = "FAILED"
        return JSONResponse({"status": "REFUSED", "code": "E102"},
                            status_code=422)
    payments[ref] = "SUCCESS"
    return {"status": "SUCCESS", "biller_reference": f"EC-{ref}"}


@app.get("/payments/{ref}")
def status(ref: str):
    return {"status": payments.get(ref, "NOT_FOUND")}


@app.post("/v2/payments")
async def pay_v2(request: Request):
    raw = await request.body()
    expected = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("X-Signature", "")):
        return JSONResponse({"status": "REFUSED", "code": "AUTH"},
                            status_code=401)
    body = json.loads(raw)
    if state["delay"]:
        await asyncio.sleep(state["delay"])
    if state["mode"] == "fail":
        return JSONResponse({"error": "internal"}, status_code=500)
    ref = body["reference"]
    payments[ref] = "SUCCESS"
    return {"status": "SUCCESS", "biller_reference": f"EC-{ref}"}
