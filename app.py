"""Control panel: ask, approve/edit/reject, mandates, logs + cost, evaluation.  streamlit run app.py"""
import json
from datetime import date

import pandas as pd
import streamlit as st

from agent import agent, engine, store

st.set_page_config(page_title="SoccerSolver · Decision Agent", page_icon="⚽", layout="wide")
con = store.db()
LEAGUE_NAMES = __import__("agent.spec", fromlist=["LEAGUES"]).LEAGUES

spend = con.execute("select coalesce(sum(cost_usd),0) from runs").fetchone()[0]
pending = con.execute("select count(*) from queue where status='pending'").fetchone()[0]
st.title("⚽ Recruitment Decision Agent")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Agent clock", str(agent.clock()), help="Replay of real history; data frozen 2026-07-06")
c2.metric("Pending approvals", pending)
c3.metric("Active mandates", con.execute("select count(*) from mandates where active=1").fetchone()[0])
c4.metric("Total LLM spend", f"${spend:.4f}")

ask_t, queue_t, mand_t, log_t, eval_t = st.tabs(["🔎 Ask", f"📥 Queue ({pending})", "📌 Mandates", "📜 Log", "📊 Evaluation"])


def money(v):
    return "–" if v is None or v != v else f"{v / 1e6:.1f}M€"


def players_table(rows, realized=False):
    df = pd.DataFrame(rows)
    out = pd.DataFrame({
        "Player": df.name, "Age": df.age, "Club": df.club_name, "League": df.league_id,
        "Value": df.value_eur.map(money), "Min (12m)": df.minutes_365.astype(int),
        "P(fit)": df.p_fit_cal.map("{:.0%}".format), "P(success)": df.p_success.map("{:.0%}".format),
        "2y value p10–p90": [f"{money(a)}–{money(b)}" for a, b in zip(df.value_2y_p10, df.value_2y_p90)],
        "Source": df.url})
    if realized:
        out["Real value 2y later"] = df.value_2y.map(money)
        out["Real minutes next 12m"] = df.minutes_next.fillna(0).astype(int)
    st.dataframe(out, hide_index=True, column_config={"Source": st.column_config.LinkColumn(display_text="Transfermarkt")})


with ask_t:
    text = st.text_input("Describe the problem", "we need a left back under 3M€ who fits LaLiga")
    as_of = st.date_input("Decision date (past dates = honest backtest: only data known then is used)",
                          agent.clock(), min_value=date(2017, 7, 1), max_value=engine.LATEST)
    if st.button("Decide", type="primary"):
        with st.spinner("Formalizing → scoring → solving MILP → writing memo"):
            st.session_state.memo, _ = agent.ask(text, as_of)
    memo = st.session_state.get("memo")
    if memo:
        spec = memo["spec"]
        l, r = st.columns([1, 1])
        with l:
            st.subheader("1 · Formalized problem")
            st.code(memo["formulation"] or "no feasible formulation", language=None)
            st.caption("Assumptions the agent made: " + " · ".join(spec.assumptions or ["none"]))
        with r:
            st.subheader("2 · Decision memo")
            st.write(memo["explanation"])
            tr = memo.get("track_record")
            if tr:
                st.caption(f"Track record of this objective in the 2018–2023 backtest: {tr['success']:.0%} of picks "
                           f"held value and played ≥900 min (n={tr['decisions']}).")
        if memo["picks"]:
            past = memo["as_of"] <= date(2024, 6, 1)
            st.subheader("3 · Decision and next-best alternatives")
            players_table(memo["picks"] + [a[0] for a in memo["alternatives"]], realized=False)
            if past:
                with st.expander("🔮 What really happened (only possible because this decision is in the past)"):
                    players_table(memo["picks"] + [a[0] for a in memo["alternatives"]], realized=True)
        st.caption(f"{memo['eligible']} eligible players · data as of {memo['as_of']} · "
                   f"{memo['picks'][0]['source'] if memo['picks'] else ''}")

with queue_t:
    items = con.execute("select * from queue where status='pending' order by id desc").fetchall()
    if not items:
        st.info("Nothing waiting. Save a mandate and advance the clock: the agent will propose candidates on its own.")
    for it in items:
        p = json.loads(it["payload"])
        with st.container(border=True):
            st.markdown(f"**#{it['id']} · {it['title']}**")
            if it["kind"] == "candidate":
                st.caption(f"Why now: {p['reason']} · decided on data as of {p['as_of']}")
                players_table([p["player"]])
                draft = st.text_area("Outreach draft (irreversible once approved — edit freely)", p["draft"],
                                     key=f"d{it['id']}", height=140)
            else:
                st.caption("Approving saves this request as a standing mandate the agent re-runs every week.")
                draft = None
            a, b, _ = st.columns([1, 1, 6])
            if a.button("✅ Approve", key=f"a{it['id']}"):
                agent.decide_item(it["id"], "approved", edited_draft=draft if draft != p.get("draft") else None)
                st.rerun()
            if b.button("❌ Reject", key=f"r{it['id']}"):
                agent.decide_item(it["id"], "rejected")
                st.rerun()

with mand_t:
    st.write(f"Clock: **{agent.clock()}**. In production this runs on a cron (`python -m agent.scheduler live`); "
             "for the demo `python -m agent.scheduler replay 2025-05-01` replays real weeks.")
    a, b, c = st.columns(3)
    if a.button("⏩ Advance one week and run"):
        with st.spinner("Re-running every mandate…"):
            d = agent.advance(7)
            st.toast(f"{d}: {len(agent.tick(d))} new proposals")
        st.rerun()
    if b.button("▶ Run all mandates now"):
        st.toast(f"{len(agent.tick(agent.clock(), trigger='manual'))} new proposals")
        st.rerun()
    new_clock = c.date_input("Set clock", agent.clock(), min_value=date(2018, 7, 1), max_value=engine.LATEST)
    if new_clock != agent.clock():
        store.put("clock", str(new_clock))
        st.rerun()
    for m in con.execute("select * from mandates order by id desc").fetchall():
        seen = pd.read_sql("select name, first_seen, verdict from seen where mandate_id=?", con, params=(m["id"],))
        with st.container(border=True):
            st.markdown(f"**#{m['id']} · {m['text']}** {'🟢 active' if m['active'] else '⏸ paused'}")
            st.caption("Memory: players already proposed and the human verdict (rejected players are never proposed again)")
            st.dataframe(seen, hide_index=True)
            if st.button("Pause" if m["active"] else "Resume", key=f"m{m['id']}"):
                con.execute("update mandates set active=1-active where id=?", (m["id"],))
                con.commit()
                st.rerun()

with log_t:
    runs = pd.read_sql("select id, datetime(started,'unixepoch') started, trigger, input, status, "
                       "round(cost_usd,5) cost_usd, round(ended-started,1) seconds from runs order by id desc", con)
    st.dataframe(runs, hide_index=True)
    if len(runs):
        rid = st.selectbox("Inspect run", runs.id)
        ev = pd.read_sql("select datetime(ts,'unixepoch') ts, kind, name, ms, round(cost_usd,6) cost_usd, payload "
                         "from events where run_id=? order by id", con, params=(int(rid),))
        st.dataframe(ev, hide_index=True)

with eval_t:
    bt = json.loads(engine.BACKTEST.read_text())
    st.subheader(f"Backtest: {bt['decisions']} decisions per strategy, summers {bt['years'][0]}–{bt['years'][-1]}")
    st.caption("Each mandate decided with models trained only on data available that summer; graded on what "
               "actually happened. success = held market value after 2 years AND played ≥900 min next season.")
    st.dataframe(pd.DataFrame(bt["summary"]), hide_index=True)
    st.write("Paired vs strongest naive heuristic (youngest eligible):")
    st.json(bt["paired_vs_youngest"], expanded=False)
    l, r = st.columns(2)
    with l:
        fc = bt["fit_calibration"]
        st.write(f"Fit model on {fc['n']:,} real held-out transfers — AUC {fc['auc_on_real_movers']}")
        st.dataframe(pd.DataFrame(fc["bins"]), hide_index=True)
    with r:
        st.metric("80% value interval coverage", f"{bt['interval_80_coverage']:.0%}", "target 80%", delta_color="off")
        pr = engine.BACKTEST.parent / "parse_results.json"
        if pr.exists():
            st.metric("NL → spec field accuracy (20 requests, EN/ES/PT)", f"{json.loads(pr.read_text())['field_accuracy']:.0%}")
