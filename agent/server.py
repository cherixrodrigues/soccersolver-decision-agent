"""HTTP API over the agent + the control panel (web/).   python -m agent.server  ->  http://localhost:8000"""
import json
import math
import threading
from datetime import date, datetime
from pathlib import Path

import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent import agent, engine, reverse, store

WEB = Path(__file__).resolve().parent.parent / "web"
app = FastAPI(title="Recruitment Decision Agent")
LOCK = threading.Lock()  # ponytail: one request at a time (single-user panel); per-resource locks if multi-user


def clean(x):
    """Make engine output JSON-safe: NaN -> null, dates -> ISO, numpy -> python, pydantic -> dict."""
    if isinstance(x, BaseModel):
        return clean(x.model_dump(mode="json"))
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (date, datetime)):
        return x.isoformat()[:10]
    if isinstance(x, np.generic):
        x = x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if hasattr(x, "isoformat"):  # pandas Timestamp
        return x.isoformat()[:10]
    return x


def ok(obj) -> Response:
    return Response(json.dumps(clean(obj)), media_type="application/json")


@app.get("/api/state")
def state():
    con = store.db()
    with LOCK:
        return ok({
            "clock": agent.clock(), "latest": engine.LATEST,
            "pending": con.execute("select count(*) from queue where status='pending'").fetchone()[0],
            "mandates": con.execute("select count(*) from mandates where active=1").fetchone()[0],
            "runs": con.execute("select count(*) from runs").fetchone()[0],
            "spend": con.execute("select coalesce(sum(cost_usd),0) from runs").fetchone()[0]})


class Ask(BaseModel):
    text: str
    as_of: date | None = None


@app.post("/api/ask")
def ask(body: Ask):
    if not body.text.strip():
        raise HTTPException(400, "Describe what you need, for example: a left back under 3M€ for LaLiga.")
    with LOCK:
        memo, qid = agent.ask(body.text.strip(), body.as_of)
    memo["queue_id"] = qid
    memo["realized_available"] = memo["as_of"] <= date(2024, 6, 1)
    return ok(memo)


class Refine(BaseModel):
    spec: dict
    instruction: str
    request: str
    as_of: date | None = None


@app.post("/api/refine")
def refine(body: Refine):
    if not body.instruction.strip():
        raise HTTPException(400, "Say what to change, for example: younger, or only left-footed.")
    with LOCK:
        memo, qid = agent.refine(body.spec, body.instruction.strip(), body.request, body.as_of)
    memo["queue_id"] = qid
    memo["realized_available"] = memo["as_of"] <= date(2024, 6, 1)
    return ok(memo)


class SpecBody(BaseModel):
    spec: dict
    label: str = ""
    as_of: date | None = None


@app.post("/api/relax")
def relax(body: SpecBody):
    with LOCK:
        return ok(agent.find_relaxations(body.spec, body.as_of))


@app.post("/api/decide_spec")
def decide_spec(body: SpecBody):
    with LOCK:
        memo, qid = agent.decide_spec(body.spec, body.label or "adjusted search", body.as_of)
    memo["queue_id"] = qid
    memo["realized_available"] = memo["as_of"] <= date(2024, 6, 1)
    return ok(memo)


@app.get("/api/clubs_for")
def clubs_for(name: str, as_of: date | None = None):
    if len(name.strip()) < 3:
        raise HTTPException(400, "Type at least three letters of the player's name.")
    with LOCK:
        out = reverse.clubs_for(name.strip(), as_of)
    rev = engine.BACKTEST.with_name("reverse_eval.json")
    out["validation"] = json.loads(rev.read_text()) if rev.exists() else None
    return ok(out)


@app.get("/api/queue")
def queue():
    with LOCK:
        rows = store.db().execute("select * from queue where status='pending' order by id desc").fetchall()
    return ok([{**dict(r), "payload": json.loads(r["payload"])} for r in rows])


class Verdict(BaseModel):
    verdict: str
    draft: str | None = None


@app.post("/api/queue/{qid}")
def decide(qid: int, body: Verdict):
    if body.verdict not in ("approved", "rejected"):
        raise HTTPException(400, "verdict must be approved or rejected")
    with LOCK:
        item = store.db().execute("select payload from queue where id=?", (qid,)).fetchone()
        if not item:
            raise HTTPException(404, f"No proposal #{qid}")
        original = json.loads(item["payload"]).get("draft")
        agent.decide_item(qid, body.verdict, edited_draft=body.draft if body.draft and body.draft != original else None)
    return ok({"ok": True})


@app.get("/api/mandates")
def mandates():
    con = store.db()
    with LOCK:
        ms = [dict(m) for m in con.execute("select * from mandates order by id desc")]
        for m in ms:
            m["seen"] = [dict(r) for r in con.execute(
                "select name, first_seen, verdict from seen where mandate_id=? order by first_seen", (m["id"],))]
    return ok(ms)


@app.post("/api/mandates/{mid}/toggle")
def toggle(mid: int):
    con = store.db()
    with LOCK:
        con.execute("update mandates set active=1-active where id=?", (mid,))
        con.commit()
    return ok({"ok": True})


class Tick(BaseModel):
    advance_days: int = 7
    clock: date | None = None


@app.post("/api/tick")
def tick(body: Tick):
    with LOCK:
        if body.clock:
            store.put("clock", str(min(body.clock, engine.LATEST)))
        d = agent.advance(body.advance_days) if body.advance_days else agent.clock()
        created = agent.tick(d, trigger="manual")
    return ok({"clock": d, "created": len(created)})


@app.get("/api/runs")
def runs():
    con = store.db()
    with LOCK:
        return ok([dict(r) for r in con.execute(
            "select id, started, trigger, input, status, cost_usd, ended - started as seconds "
            "from runs order by id desc limit 200")])


@app.get("/api/runs/{rid}")
def run_events(rid: int):
    con = store.db()
    with LOCK:
        return ok([{**dict(r), "payload": json.loads(r["payload"])} for r in con.execute(
            "select id, ts, kind, name, ms, cost_usd, payload from events where run_id=? order by id", (rid,))])


@app.get("/api/eval")
def evaluation():
    out = json.loads(engine.BACKTEST.read_text())
    pr = engine.BACKTEST.parent / "parse_results.json"
    out["parse"] = json.loads(pr.read_text()) if pr.exists() else None
    seeds = engine.BACKTEST.with_name("seeds_summary.json")
    out["seeds"] = json.loads(seeds.read_text()) if seeds.exists() else None
    return ok(out)


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/", StaticFiles(directory=WEB), name="web")

if __name__ == "__main__":
    print("Control panel: http://localhost:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
