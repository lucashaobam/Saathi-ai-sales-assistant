"""FastAPI app: REST API + the one-page console.

Run:  python -m app.main     then open http://127.0.0.1:8000 in Chrome.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, config, logic, testbench
from .data import data_notes, load
from .llm import LLMNotConfigured, get_llm, is_configured
from .session import CallSession, now_ist
from .store import Store

STATIC = Path(__file__).resolve().parents[1] / "static"

app = FastAPI(title="Saathi: AI sales agent for General Trade")
DATA = load(config.DATA_FILE, config.AS_OF)
STORE = Store()
SESSIONS: dict[str, CallSession] = {}


def _llm():
    try:
        return get_llm()
    except LLMNotConfigured as e:
        raise HTTPException(503, str(e))


def _llm_error(e: Exception) -> HTTPException:
    msg = str(e)
    if "api key" in msg.lower() or "401" in msg or "403" in msg:
        return HTTPException(502, "The AI service rejected the API key. Check GEMINI_API_KEY in .env.")
    if "404" in msg and "model" in msg.lower():
        return HTTPException(502, f"Model '{config.LLM_MODEL}' not found. Set LLM_MODEL in .env to a current Gemini model.")
    if "503" in msg or "high demand" in msg.lower() or "unavailable" in msg.lower():
        return HTTPException(503, "Google's Gemini models are busy right now (all fallbacks tried). Wait 30 seconds and press Call again.")
    return HTTPException(502, f"AI service error: {msg[:300]}")


def _now(t: Optional[str]) -> datetime:
    n = now_ist()
    if t:
        try:
            h, m = (int(x) for x in t.split(":"))
            n = n.replace(hour=h, minute=m)
        except ValueError:
            pass
    return n


# ------------------------------------------------------------------ meta
@app.get("/api/health")
def health():
    return {"ok": True, "llm_configured": is_configured(), "model": config.LLM_MODEL,
            "base_url": config.LLM_BASE_URL, "data_file": DATA.source,
            "counts": {"retailers": len(DATA.retailers), "products": len(DATA.products),
                       "history_rows": sum(len(v) for v in DATA.history.values()),
                       "inventory_rows": len(DATA.inventory), "scenarios": len(DATA.scenarios)},
            "warnings": DATA.warnings[:20], "findings": DATA.findings, "data_notes": data_notes(DATA),
            "data_as_of": DATA.data_as_of, "as_of": DATA.as_of, "readme_rules": DATA.readme, "server_time_ist": now_ist().strftime("%H:%M")}


# ------------------------------------------------------------------ planner
def _dnc_requests() -> set:
    return {d["retailer_id"] for d in STORE.items["dnc_requests"] if not d.get("test")}


@app.get("/api/planner")
def planner(time: Optional[str] = None):
    attempts: dict[str, int] = {}
    for c in STORE.items["calls"]:
        if c.get("outcome") == "no_answer" and not c.get("test"):
            attempts[c["retailer_id"]] = attempts.get(c["retailer_id"], 0) + 1
    callbacks = {c["retailer_id"]: c["when"] for c in STORE.items["callbacks"] if not c.get("test")}
    rows = logic.plan_calls(DATA, _now(time), attempts, callbacks, _dnc_requests())
    summary: dict[str, int] = {}
    for r in rows:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    return {"time": _now(time).strftime("%H:%M"), "summary": summary, "rows": rows}


@app.get("/api/retailers/{rid}")
def retailer(rid: str):
    r = DATA.retailer(rid)
    if not r:
        raise HTTPException(404, "Unknown retailer")
    r = {**r, "dnc": bool(r.get("dnc") or r["retailer_id"] in _dnc_requests())}
    return {"retailer": {k: v for k, v in r.items()},
            "recommendations": logic.recommend(DATA, rid),
            "cross_sell": logic.cross_sell_candidate(DATA, rid),
            "orders": [o for o in STORE.items["orders"] if o["retailer_id"] == r["retailer_id"] and not o.get("test")][-5:]}


# ------------------------------------------------------------------ calls
class StartCall(BaseModel):
    retailer_id: str


class Say(BaseModel):
    text: str
    confidence: Optional[float] = None


@app.post("/api/calls")
def start(body: StartCall):
    r = DATA.retailer(body.retailer_id)
    if not r:
        raise HTTPException(404, "Unknown retailer")
    if r.get("dnc") or r["retailer_id"] in _dnc_requests():
        raise HTTPException(409, "This outlet is flagged do-not-call.")
    llm = _llm()
    s = CallSession(DATA, STORE, r)
    try:
        out = agent.start_call(s, llm)
    except HTTPException:
        raise
    except Exception as e:
        raise _llm_error(e)
    SESSIONS[s.id] = s
    return {"call_id": s.id, **out}


@app.post("/api/calls/{cid}/say")
def say(cid: str, body: Say):
    s = SESSIONS.get(cid)
    if not s:
        raise HTTPException(404, "Unknown call")
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "Empty text")
    try:
        return agent.respond(s, _llm(), text, body.confidence)
    except HTTPException:
        raise
    except Exception as e:
        raise _llm_error(e)


@app.post("/api/calls/{cid}/hangup")
def hangup(cid: str):
    s = SESSIONS.get(cid)
    if not s:
        raise HTTPException(404, "Unknown call")
    if not s.ended:
        s.finish("hung_up" if s.order.status != "confirmed" else "order", "retailer or operator hung up")
    return s.state()


@app.post("/api/calls/no-answer")
def no_answer(body: StartCall):
    r = DATA.retailer(body.retailer_id)
    if not r:
        raise HTTPException(404, "Unknown retailer")
    s = CallSession(DATA, STORE, r)
    s.finish("no_answer", "simulated unanswered call")
    return {"ok": True}


@app.get("/api/calls/{cid}")
def call_state(cid: str):
    s = SESSIONS.get(cid)
    if not s:
        raise HTTPException(404, "Unknown call")
    return s.state()


# ------------------------------------------------------------------ records
@app.get("/api/orders")
def orders():
    return [o for o in reversed(STORE.items["orders"]) if not o.get("test")]


@app.get("/api/tickets")
def tickets():
    return {"tickets": [t for t in reversed(STORE.items["tickets"]) if not t.get("test")],
            "callbacks": [c for c in reversed(STORE.items["callbacks"]) if not c.get("test")]}


@app.get("/api/calls")
def calls():
    return [c for c in reversed(STORE.items["calls"]) if not c.get("test")]


@app.get("/api/dashboard")
def dashboard():
    return STORE.dashboard()


@app.post("/api/reset")
def reset():
    STORE.reset()
    SESSIONS.clear()
    return {"ok": True}


# Mock distributor OMS: shows the payload a real integration would receive.
@app.get("/api/oms/orders/{order_id}")
def oms_order(order_id: str):
    for o in STORE.items["orders"]:
        if o["order_id"] == order_id:
            return JSONResponse({k: v for k, v in o.items() if k != "test"})
    raise HTTPException(404, "Unknown order")


# ------------------------------------------------------------------ test bench
@app.get("/api/testbench/scenarios")
def scenarios():
    return testbench.scenario_list(DATA)


@app.post("/api/testbench/run/{sid}")
def run_one(sid: str):
    sc = next((s for s in testbench.scenario_list(DATA) if str(s.get("scenario_id")) == sid), None)
    if not sc:
        raise HTTPException(404, "Unknown scenario")
    try:
        return testbench.run_scenario(DATA, STORE, _llm(), sc)
    except HTTPException:
        raise
    except Exception as e:
        raise _llm_error(e)


# ------------------------------------------------------------------ static
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


def run():
    import uvicorn
    print(f"\n  Saathi is running:  http://{config.HOST}:{config.PORT}   (open it in Google Chrome)\n")
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, reload=False)


if __name__ == "__main__":
    run()
