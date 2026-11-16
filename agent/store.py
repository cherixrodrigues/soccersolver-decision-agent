"""Persistent state + observability: runs, every event (tool/LLM call, decision) with cost, approval queue."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "state.sqlite"

SCHEMA = """
create table if not exists runs(id integer primary key, started real, trigger text, input text,
  status text, cost_usd real default 0, ended real);
create table if not exists events(id integer primary key, run_id int, ts real, kind text, name text,
  payload text, cost_usd real default 0, ms int);
create table if not exists mandates(id integer primary key, text text, spec text, active int default 1,
  created real, last_run real);
create table if not exists queue(id integer primary key, run_id int, mandate_id int, created real,
  kind text, title text, payload text, status text default 'pending', decided real, note text);
create table if not exists seen(mandate_id int, player_id int, name text, first_seen text, verdict text,
  primary key (mandate_id, player_id));
create table if not exists kv(k text primary key, v text);
"""


def get(k: str, default=None):
    r = db().execute("select v from kv where k=?", (k,)).fetchone()
    return json.loads(r[0]) if r else default


def put(k: str, v):
    con = db()
    con.execute("insert or replace into kv values(?,?)", (k, json.dumps(v, default=str)))
    con.commit()


_con: sqlite3.Connection | None = None
_lock = threading.RLock()


def db():
    """One connection per process (two connections in one process deadlock on uncommitted writes).
    WAL + timeout so the scheduler process and the control panel can write concurrently."""
    global _con
    with _lock:
        if _con is None:
            _con = sqlite3.connect(PATH, timeout=30, check_same_thread=False)
            _con.row_factory = sqlite3.Row
            _con.execute("pragma journal_mode=wal")
            _con.executescript(SCHEMA)
        return _con


_current_run: int | None = None


@contextmanager
def run(trigger: str, input: str):
    """Every agent execution is a run; events inside it are attributed to it."""
    global _current_run
    con = db()
    rid = con.execute("insert into runs(started,trigger,input,status) values(?,?,?, 'running')",
                      (time.time(), trigger, input)).lastrowid
    con.commit()
    prev, _current_run = _current_run, rid
    status = "error"
    try:
        yield rid
        status = "ok"
    except Exception as e:
        log("error", type(e).__name__, {"error": str(e)})
        raise
    finally:
        _current_run = prev
        con.execute("update runs set status=?, ended=?, cost_usd=(select coalesce(sum(cost_usd),0) "
                    "from events where run_id=?) where id=?", (status, time.time(), rid, rid))
        con.commit()


def log(kind: str, name: str, payload, cost_usd: float = 0.0, ms: int = 0):
    con = db()
    con.execute("insert into events(run_id,ts,kind,name,payload,cost_usd,ms) values(?,?,?,?,?,?,?)",
                (_current_run, time.time(), kind, name, json.dumps(payload, default=str), cost_usd, ms))
    con.commit()


@contextmanager
def tool(name: str, args: dict):
    """Wrap a tool call: logs args, result summary and latency."""
    t0 = time.perf_counter()
    out = {}
    yield out
    log("tool", name, {"args": args, "result": out}, ms=int((time.perf_counter() - t0) * 1000))
