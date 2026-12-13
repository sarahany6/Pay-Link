"""Mock TopUpNet: answers ACCEPTED first, sends the real result by callback."""

import asyncio
import hashlib
import hmac
import json
import os

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="Mock TopUpNet")
state = {"mode": "ok", "delay": 0.0, "callback_delay": 1.0}
payments = {}
CALLBACK_URL = os.getenv("PAYLINK_CALLBACK_URL",
                         "http://app:8000/callbacks/topupnet")
SECRET = os.getenv("TOPUPNET_SECRET", "")


async def send_callback(ref: str, times: int = 1):
    body = {
        "reference": ref,
        "status": payments[ref]["status"],
        "biller_reference": payments[ref]["biller_reference"],
    }
    raw = json.dumps(body, separators=(",", ":")).encode()
    sig = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
    headers = {"content-type": "application/json",
               "X-Callback-Signature": sig}
    async with httpx.AsyncClient(timeout=5) as client:
        for _ in range(times):
            try:
                await client.post(CALLBACK_URL, content=raw, headers=headers)
            except httpx.HTTPError:
                pass


async def delayed_callback(ref: str):
    await asyncio.sleep(state["callback_delay"])
    await send_callback(ref)


@app.post("/admin/mode")
def set_mode(body: dict):
    state.update(body)
    return state


@app.post("/admin/send-callback")
async def admin_send_callback(reference: str, times: int = 2):
    # Hard case 6: the same callback arrives more than once.
    await send_callback(reference, times)
    return {"sent": times}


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
    failed = state["mode"] == "refuse"
    payments[ref] = {
        "status": "FAILED" if failed else "SUCCESS",
        "biller_reference": f"TU-{ref}",
    }
    asyncio.create_task(delayed_callback(ref))
    return {"status": "ACCEPTED"}


@app.get("/payments/{ref}")
def status(ref: str):
    p = payments.get(ref)
    return {"status": p["status"] if p else "NOT_FOUND"}
