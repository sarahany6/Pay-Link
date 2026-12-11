"""Mock ElectroCo: JSON over REST, answers in under a second."""

import asyncio

from fastapi import FastAPI
from fastapi.responses import JSONResponse

app = FastAPI(title="Mock ElectroCo")
state = {"mode": "ok", "delay": 0.0}
payments = {}


@app.post("/admin/mode")
def set_mode(body: dict):
    # Example: {"mode": "refuse", "delay": 12}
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
