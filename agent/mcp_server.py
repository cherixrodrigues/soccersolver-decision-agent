"""MCP server: the agent's tools for any MCP client (Claude Desktop, Claude Code, Cursor...).

    claude mcp add recruitment -- <repo>/.venv/Scripts/python -m agent.mcp_server      (Windows)
    claude mcp add recruitment -- <repo>/.venv/bin/python -m agent.mcp_server          (macOS / Linux)

Read-and-propose only: sending a message to a player's representative still requires a human click in the
control panel (http://localhost:8000/#approvals). Every call is logged in the same audit log, with its cost.
"""
import json
from datetime import date

from mcp.server.mcpserver import MCPServer

from agent import agent, engine, reverse, store

server = MCPServer("recruitment-desk", log_level="WARNING", instructions=(
    "Football recruitment decisions on real Transfermarkt data. Use `decide` for a recruitment need in plain "
    "language, `refine` to change the last answer, `find_relaxations` when nothing is eligible. Numbers come from "
    "an optimizer, not from you: quote them, cite the Transfermarkt links, and never invent players."))


def _player(p: dict) -> dict:
    keys = ("name", "age", "position", "club_name", "league_id", "value_eur", "minutes_365", "p_success",
            "p_fit_cal", "value_2y_p10", "value_2y_p50", "value_2y_p90", "url", "value_2y", "minutes_next")
    return {k: p.get(k) for k in keys}


def _summary(memo: dict) -> dict:
    past = memo["as_of"] <= date(2024, 6, 1)
    return {
        "decision_date": str(memo["as_of"]), "eligible_players": memo["eligible"],
        "formulation": memo.get("formulation"), "assumptions": memo["spec"].assumptions,
        "spec": memo["spec"].model_dump(mode="json"),
        "picks": [_player(p) for p in memo["picks"]],
        "alternatives": [_player(a[0]) for a in memo.get("alternatives", [])],
        "memo": memo.get("explanation"), "changes": memo.get("changes"),
        "note": "value_2y and minutes_next are what really happened (past decision dates only)." if past
        else "Live decision: outcomes are unknown.",
        "track_record_on_held_out_seasons": memo.get("track_record"),
    }


def _date(as_of: str | None) -> date | None:
    return date.fromisoformat(as_of) if as_of else None


@server.tool()
def decide(request: str, as_of: str | None = None) -> dict:
    """Decide who to sign. `request` is a recruitment need in plain language, e.g. 'a left back under 3M€ who fits
    LaLiga'. `as_of` (YYYY-MM-DD, 2017-07-01 to 2026-07-01) replays a past date with only the data known then;
    omit it for the latest data. Returns the optimizer's pick, alternatives, formulation and confidence."""
    memo, _ = agent.ask(request, _date(as_of), trigger="mcp")
    return _summary(memo)


@server.tool()
def refine(spec: dict, instruction: str, request: str, as_of: str | None = None) -> dict:
    """Change a previous answer: pass its `spec` and `request` from `decide`, plus an instruction such as
    'younger', 'only left-footed' or 'up to 5M'. Returns the new decision and what changed."""
    memo, _ = agent.refine(spec, instruction, request, _date(as_of), trigger="mcp")
    return _summary(memo)


@server.tool()
def find_relaxations(spec: dict, as_of: str | None = None) -> list[dict]:
    """When `decide` finds no eligible player: tests small changes (budget, age, minutes, fit) and returns up to
    three that work, smallest first, each with the `spec` to pass back to `refine` or `decide`."""
    return agent.find_relaxations(spec, _date(as_of))


@server.tool()
def clubs_for_player(player_name: str, as_of: str | None = None) -> dict:
    """For a player's representative: rank the clubs in covered leagues where this player would likely play,
    where his role is not covered, and that have paid a similar fee in the last 3 years. Validated on real moves:
    see `validation` in the result."""
    out = reverse.clubs_for(player_name, _date(as_of))
    rev = engine.BACKTEST.with_name("reverse_eval.json")
    out["validation"] = json.loads(rev.read_text()) if rev.exists() else None
    return json.loads(json.dumps(out, default=lambda o: o.item() if hasattr(o, "item") else str(o)))


@server.tool()
def evidence() -> dict:
    """How well the agent did on 2021-2023, seasons it never saw while being built: success rate against simple
    scouting rules, calibration of 'will he play', and the honest caveats."""
    bt = json.loads(engine.BACKTEST.read_text())
    return {k: bt[k] for k in ("split", "years", "decisions", "summary", "paired_vs_youngest", "interval_80_coverage")} | {
        "fit_model_auc": bt["fit_calibration"]["auc_on_real_movers"],
        "definition": "success = market value held after 2 years AND >= 900 minutes the next season"}


@server.tool()
def pending_approvals() -> list[dict]:
    """Proposals waiting for a human decision (approve/edit/reject happens in the control panel)."""
    rows = store.db().execute("select id, kind, title, payload from queue where status='pending' order by id desc")
    return [{"id": r["id"], "kind": r["kind"], "title": r["title"],
             "reason": json.loads(r["payload"]).get("reason")} for r in rows]


if __name__ == "__main__":
    server.run()  # stdio
