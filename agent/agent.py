"""Orchestrator. Three entry points, all logged as runs:

ask(text)        user asks a question       -> decision memo + shortlist proposal in the queue
tick(today)      scheduler / event          -> re-runs every active mandate, proposes NEW top candidates
decide_item(id)  human approves/edits/rejects a proposal -> only then do irreversible actions run (outbox)

Memory: mandates (standing questions), seen (every player ever proposed per mandate + the human verdict;
rejected players are never proposed again), queue (proposals), kv (clock).
"""
import json
import time
from datetime import date, timedelta
from pathlib import Path

from agent import engine, spec as specmod, store
from agent.spec import ProblemSpec

OUTBOX = Path(__file__).resolve().parent.parent / "outbox"


def _json(x) -> str:
    return json.dumps(x, default=str)


def _llm_text(name: str, system: str, user: str) -> str:
    t0 = time.perf_counter()
    r = specmod._client().chat.completions.create(
        model=specmod.MODEL, temperature=0.2, extra_body={"usage": {"include": True}},
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    out = r.choices[0].message.content or ""
    u = r.usage.model_dump() if r.usage else {}
    store.log("llm", name, {"model": specmod.MODEL, "output": out, "tokens": u.get("total_tokens")},
              cost_usd=u.get("cost") or 0.0, ms=int((time.perf_counter() - t0) * 1000))
    return out


def _facts(p: dict) -> dict:
    keep = ["name", "age", "position", "foot", "club_name", "league_id", "value_eur", "value_1y_ago",
            "minutes_365", "goals_365", "assists_365", "p_fit_cal", "p_success", "value_2y_p10",
            "value_2y_p50", "value_2y_p90", "objective_pct", "url"]
    def r(k, v):
        if not isinstance(v, float) or v != v:
            return v
        return int(round(v, -3)) if k.startswith("value") else round(v, 3)  # euros to the thousand
    return {k: r(k, p[k]) for k in keep if k in p}


def explain(memo: dict) -> str:
    """LLM writes the narrative ONLY from numbers the engine produced. It cannot change the decision."""
    if not memo["picks"]:
        return "No eligible player satisfies the constraints. Relax budget, age or minutes."
    facts = {"request": memo["spec"].model_dump(mode="json"), "decision_date": memo["as_of"],
             "eligible": memo["eligible"], "picks": [_facts(p) for p in memo["picks"]],
             "runner_up": [_facts(p) for p in (memo["alternatives"] or [[]])[0]],
             "backtest_track_record": memo["track_record"],
             "target_league_median_value_eur": memo["target_league_median_value"]}
    text = _llm_text("explain", (
        "You are a sporting director's analyst. The optimizer has ALREADY decided: the players in `picks` are "
        "the decision. Explain it; never contradict, re-rank or second-guess it. "
        "Write exactly three short paragraphs in plain English, max 120 words in total, with NO headings, labels "
        "or bullet points: first, who to sign and why, citing two or three numbers; second, the main risk; third, "
        "how confident to be and why (fit and success probabilities, the two-year value range). Do not quote "
        "backtest statistics, they are shown elsewhere. Use ONLY numbers present in the JSON; never invent stats "
        "or players. Field meanings: p_fit_cal = probability he plays >=900 min after "
        "moving to the target league; p_success = probability he holds his value AND plays; objective_pct = "
        "percentile among eligible players (100 = best). Write for a club owner: NEVER print field names or "
        "snake_case; say 'fit probability 57%', 'top 1% of 40 eligible players', money as '€6.1M'."),
        _json(facts))
    # guardrail: the narrative must name the solver's pick, otherwise fall back to a deterministic memo
    if not all(p["name"].split()[-1] in text for p in memo["picks"]):
        store.log("guardrail", "explanation_rejected", {"reason": "pick not named", "text": text})
        p = memo["picks"][0]
        text = (f"Recommendation: {p['name']} ({p['club_name']}), {p['value_eur'] / 1e6:.1f}M€. "
                f"P(success) {p['p_success']:.0%}, P(fit) {p['p_fit_cal']:.0%}, 2y value "
                f"{p['value_2y_p10'] / 1e6:.1f}–{p['value_2y_p90'] / 1e6:.1f}M€ (80% interval). Source: {p['url']}")
    return text


def draft_outreach(p: dict, spec: ProblemSpec) -> str:
    return _llm_text("draft_outreach", (
        "Draft a short, professional first message (max 90 words) from a club's sporting director to the "
        "representative of a football player, asking about availability and conditions. No promises, no "
        "figures. If the agency is unknown, address it to the player's club. Plain text, no subject line."),
        _json({"player": p["name"], "club": p["club_name"], "agency": p.get("agent_name"),
               "position": p["position"], "our_league": specmod.LEAGUES.get(spec.target_league)}))


def enqueue(kind: str, title: str, payload: dict, mandate_id: int | None = None) -> int:
    con = store.db()
    qid = con.execute("insert into queue(run_id,mandate_id,created,kind,title,payload) values(?,?,?,?,?,?)",
                      (store._current_run, mandate_id, time.time(), kind, title, _json(payload))).lastrowid
    con.commit()
    store.log("proposal", kind, {"queue_id": qid, "title": title})
    return qid


def ask(text: str, as_of: date | None = None) -> tuple[dict, int]:
    with store.run("user", text):
        spec = specmod.parse(text)
        memo = engine.decide(spec, as_of)
        memo["explanation"] = explain(memo)
        names = ", ".join(p["name"] for p in memo["picks"]) or "nothing"
        con = store.db()  # asking again replaces the still-pending shortlist for the same request
        con.execute("update queue set status='superseded', decided=? where kind='shortlist' and status='pending' "
                    "and json_extract(payload,'$.text')=?", (time.time(), text))
        con.commit()
        qid = enqueue("shortlist", f"Shortlist: {names} — save as standing mandate?",
                      {"text": text, "spec": spec.model_dump(mode="json"), "memo": memo})
    return memo, qid


def save_mandate(text: str, spec: dict) -> int:
    con = store.db()
    mid = con.execute("insert into mandates(text,spec,created) values(?,?,?)",
                      (text, _json(spec), time.time())).lastrowid
    con.commit()
    store.log("memory", "mandate_saved", {"mandate_id": mid, "text": text})
    return mid


def events_for(today: date) -> list[str]:
    """Calendar events from real-world football rules (summer/winter windows)."""
    ev = []
    if date(today.year, 6, 1) <= today < date(today.year, 6, 8) or date(today.year, 1, 1) <= today < date(today.year, 1, 8):
        ev.append("transfer_window_opens")
    if date(today.year, 8, 25) <= today <= date(today.year, 9, 1) or date(today.year, 1, 25) <= today <= date(today.year, 1, 31):
        ev.append("transfer_deadline_week")
    return ev


EVENT_TEXT = {"transfer_window_opens": "The transfer window has just opened.",
              "transfer_deadline_week": "It is deadline week."}


def _reason(p: dict, events: list[str]) -> str:
    """Why this player surfaced now, in sentences a sporting director reads without a glossary."""
    bits = []
    if p.get("value_1y_ago") and p["value_eur"] < 0.8 * p["value_1y_ago"]:
        bits.append(f"His market value fell {1 - p['value_eur'] / p['value_1y_ago']:.0%} in a year "
                    f"(€{p['value_1y_ago'] / 1e6:.1f}M to €{p['value_eur'] / 1e6:.1f}M).")
    ahead = ("every other eligible player" if p["objective_pct"] >= 99.5
             else f"{p['objective_pct']:.0f}% of eligible players")
    bits.append(f"He now ranks in the top three for this search, ahead of {ahead}.")
    bits += [EVENT_TEXT.get(e, e) for e in events]
    return " ".join(bits)


def tick(today: date, trigger: str = "schedule") -> list[int]:
    """Proactive loop: re-decide every active mandate at `today`; propose only players never seen before."""
    events = events_for(today)
    created = []
    with store.run(trigger, f"tick {today}" + (f" {events}" if events else "")):
        store.log("event", "tick", {"today": today, "events": events})
        con = store.db()
        for m in con.execute("select * from mandates where active=1").fetchall():
            seen = {r["player_id"]: r["verdict"] for r in
                    con.execute("select player_id, verdict from seen where mandate_id=?", (m["id"],))}
            rejected = {pid for pid, v in seen.items() if v == "rejected"}
            spec = ProblemSpec.model_validate_json(m["spec"]).model_copy(update={"as_of": None})
            memo = engine.decide(spec, today, exclude=rejected)
            top3 = memo["picks"] + [a[0] for a in memo["alternatives"][:2]]
            for p in top3:
                if p["player_id"] in seen:
                    continue
                con.execute("insert into seen values(?,?,?,?,?)",
                            (m["id"], p["player_id"], p["name"], str(today), "proposed"))
                con.commit()
                created.append(enqueue(
                    "candidate", f"New candidate for “{m['text']}”: {p['name']} ({p['club_name']})",
                    {"mandate": m["text"], "spec": spec.model_dump(mode="json"), "as_of": today,
                     "player": p, "reason": _reason(p, events), "formulation": memo["formulation"],
                     "draft": draft_outreach(p, spec)}, mandate_id=m["id"]))
            con.execute("update mandates set last_run=? where id=?", (time.time(), m["id"]))
            con.commit()
    return created


def decide_item(qid: int, verdict: str, note: str = "", edited_draft: str | None = None):
    """Human in the loop. Irreversible actions (sending outreach) only happen here, after approval."""
    assert verdict in ("approved", "rejected")
    con = store.db()
    item = con.execute("select * from queue where id=?", (qid,)).fetchone()
    if item["status"] != "pending":
        return
    payload = json.loads(item["payload"])
    with store.run("human", f"{verdict} queue#{qid}"):
        if item["kind"] == "shortlist" and verdict == "approved":
            mid = save_mandate(payload["text"], payload["spec"])
            memo = payload["memo"]  # players already shown in the memo are not "new" for the mandate
            for p in memo["picks"] + [a[0] for a in memo["alternatives"][:2]]:
                con.execute("insert or ignore into seen values(?,?,?,?,?)",
                            (mid, p["player_id"], p["name"], str(memo["as_of"]), "shown"))
        if item["kind"] == "candidate":
            con.execute("update seen set verdict=? where mandate_id=? and player_id=?",
                        (verdict, item["mandate_id"], payload["player"]["player_id"]))
            if verdict == "approved":  # irreversible: the message leaves the building
                OUTBOX.mkdir(exist_ok=True)
                p = payload["player"]
                f = OUTBOX / f"{qid:04d}_{p['player_id']}.md"
                f.write_text(f"To: {p.get('agent_name') or p['club_name']} (re: {p['name']})\n"
                             f"Source: {p['url']}\n\n{edited_draft or payload['draft']}\n", encoding="utf-8")
                store.log("action", "send_outreach", {"queue_id": qid, "file": f.name, "edited": bool(edited_draft)})
        con.execute("update queue set status=?, decided=?, note=? where id=?", (verdict, time.time(), note, qid))
        con.commit()
        store.log("human", verdict, {"queue_id": qid, "kind": item["kind"], "note": note})


def clock() -> date:
    return date.fromisoformat(store.get("clock", str(engine.LATEST)))


def advance(days: int = 7) -> date:
    d = min(clock() + timedelta(days=days), engine.LATEST)
    store.put("clock", str(d))
    return d


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    # smoke test in replay mode: ask in May 2025, save mandate, then let the agent run through the summer
    memo, qid = ask("we need a left back under 3M€ who fits LaLiga", date(2025, 5, 1))
    print(memo["formulation"], "\n\n", memo["explanation"])
    decide_item(qid, "approved")
    for d in (date(2025, 5, 8), date(2025, 6, 1)):
        print(d, "->", tick(d))
    con = store.db()
    for r in con.execute("select id, kind, title, status from queue order by id desc limit 6"):
        print(dict(r))
    print([dict(r) for r in con.execute("select id, trigger, input, round(cost_usd, 5) c from runs order by id desc limit 5")])
