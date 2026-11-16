"""Control panel: ask, approve/edit/reject, mandates, logs + cost, evaluation.  streamlit run app.py"""
import html
import json
from datetime import date

import altair as alt
import pandas as pd
import streamlit as st

from agent import agent, engine, store
from agent.spec import LEAGUES

st.set_page_config(page_title="Recruitment Decision Agent", page_icon="⚽", layout="wide")
con = store.db()

ACCENT, MUTED, INK2, GRID = "#3ecf6e", "#5b6660", "#a3aea7", "#26302b"
st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
html, body, [class*="css"], .stMarkdown, .stText, button, input, textarea {{ font-family: 'Inter', sans-serif !important; }}
.block-container {{ padding-top: 1.6rem; max-width: 1280px; }}
h1, h2, h3 {{ letter-spacing: -0.02em; }}
.hero {{ display:flex; justify-content:space-between; align-items:flex-end; margin-bottom: .4rem; }}
.hero h1 {{ font-size: 2.1rem; font-weight: 800; margin: 0; }}
.hero .sub {{ color:{INK2}; font-size: .95rem; margin-top: .2rem; }}
.kpis {{ display:grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 1rem 0 1.2rem; }}
.kpi {{ background:#141b18; border:1px solid #1f2925; border-radius:14px; padding:14px 16px; }}
.kpi .l {{ color:{INK2}; font-size:.75rem; text-transform:uppercase; letter-spacing:.06em; }}
.kpi .v {{ font-size:1.55rem; font-weight:700; margin-top:2px; font-variant-numeric: tabular-nums; }}
.pipe {{ display:flex; gap:8px; flex-wrap:wrap; margin: .3rem 0 1rem; }}
.step {{ background:#141b18; border:1px solid #1f2925; border-radius:999px; padding:6px 14px; font-size:.82rem; color:{INK2}; }}
.step b {{ color:#eaf0ec; }}
.step.done {{ border-color:{ACCENT}55; }}
.card {{ background:linear-gradient(160deg,#16201c 0%,#111815 100%); border:1px solid #23302a; border-radius:18px; padding:22px 24px; }}
.card.pick {{ border-color:{ACCENT}88; box-shadow: 0 0 0 1px {ACCENT}22, 0 12px 40px -18px {ACCENT}55; }}
.tag {{ display:inline-block; font-size:.72rem; font-weight:600; letter-spacing:.05em; text-transform:uppercase;
        padding:3px 9px; border-radius:999px; background:{ACCENT}1f; color:{ACCENT}; margin-right:6px; }}
.tag.grey {{ background:#ffffff10; color:{INK2}; }}
.pname {{ font-size:1.75rem; font-weight:800; margin:.5rem 0 .1rem; letter-spacing:-0.02em; }}
.pmeta {{ color:{INK2}; font-size:.95rem; }}
.stats {{ display:grid; grid-template-columns: repeat(4, 1fr); gap:10px; margin:18px 0 6px; }}
.stat .l {{ color:{INK2}; font-size:.72rem; text-transform:uppercase; letter-spacing:.06em; }}
.stat .v {{ font-size:1.35rem; font-weight:700; font-variant-numeric: tabular-nums; }}
.range {{ position:relative; height:44px; margin-top:14px; }}
.range .track {{ position:absolute; top:18px; left:0; right:0; height:6px; background:#ffffff12; border-radius:6px; }}
.range .band {{ position:absolute; top:16px; height:10px; background:{ACCENT}55; border-radius:6px; }}
.range .mk {{ position:absolute; top:10px; width:3px; height:22px; border-radius:2px; transform:translateX(-50%); }}
.range .lbl {{ position:absolute; top:34px; font-size:.72rem; color:{INK2}; transform:translateX(-50%); white-space:nowrap; }}
.alt {{ background:#121916; border:1px solid #1f2925; border-radius:14px; padding:14px 16px; height:100%; }}
.alt .n {{ font-weight:700; font-size:1.02rem; }}
.alt .m {{ color:{INK2}; font-size:.8rem; margin:2px 0 8px; }}
.alt .r {{ display:flex; justify-content:space-between; font-size:.82rem; color:{INK2}; }}
.alt .r b {{ color:#eaf0ec; font-variant-numeric: tabular-nums; }}
.memo {{ background:#121916; border-left:3px solid {ACCENT}; border-radius:10px; padding:16px 20px; line-height:1.6; white-space:pre-wrap; }}
.formula {{ background:#0a0f0d; border:1px solid #1f2925; border-radius:12px; padding:14px 16px; font-family: 'JetBrains Mono', ui-monospace, monospace;
            font-size:.8rem; color:#cfe9d8; white-space:pre; overflow-x:auto; }}
.real {{ margin-top:14px; padding:12px 14px; border-radius:12px; background:#ffffff08; border:1px dashed #ffffff22; font-size:.9rem; }}
.real b {{ font-variant-numeric: tabular-nums; }}
.why {{ color:{INK2}; font-size:.88rem; margin:.2rem 0 .6rem; }}
a.src {{ color:{ACCENT}; text-decoration:none; font-size:.82rem; }}
.stTabs [data-baseweb="tab"] {{ font-size:.95rem; font-weight:600; }}
</style>
""", unsafe_allow_html=True)


def esc(x) -> str:
    return html.escape(str(x))


def money(v) -> str:
    if v is None or v != v:
        return "–"
    return f"€{v / 1e6:.1f}M" if v >= 1e6 else f"€{v / 1e3:.0f}k"


def range_bar(p) -> str:
    lo, hi = p["value_2y_p10"], p["value_2y_p90"]
    top = max(hi, p["value_eur"]) * 1.08
    pos = lambda v: f"{max(0, min(100, v / top * 100)):.1f}%"  # noqa: E731
    return f"""<div class="range"><div class="track"></div>
      <div class="band" style="left:{pos(lo)};width:calc({pos(hi)} - {pos(lo)})"></div>
      <div class="mk" style="left:{pos(p['value_eur'])};background:#eaf0ec"></div>
      <div class="mk" style="left:{pos(p['value_2y_p50'])};background:{ACCENT}"></div>
      <div class="lbl" style="left:{pos(p['value_eur'])}">now {money(p['value_eur'])}</div>
      <div class="lbl" style="left:{pos(p['value_2y_p50'])};color:{ACCENT}">2y median {money(p['value_2y_p50'])}</div>
    </div><div class="why" style="margin-top:6px">80% interval in 2 years: {money(lo)} – {money(hi)}</div>"""


def player_card(p, realized: bool, label="Recommended signing") -> str:
    league = LEAGUES.get(p["league_id"], p["league_id"])
    real = ""
    if realized and p.get("value_2y") == p.get("value_2y"):
        mult = p["value_2y"] / p["value_eur"]
        played = int(p.get("minutes_next") or 0)
        real = (f'<div class="real">🔮 <b>What actually happened:</b> value 2 years later <b>{money(p["value_2y"])}</b> '
                f'(<b>{mult:.2f}×</b>), <b>{played:,}</b> minutes in the next 12 months.</div>')
    return f"""<div class="card pick">
      <span class="tag">{esc(label)}</span><span class="tag grey">{esc(p['position'])}</span>
      <div class="pname">{esc(p['name'])}</div>
      <div class="pmeta">{p['age']} y/o · {esc(p['club_name'])} · {esc(league)} · {esc(p.get('foot') or '')} foot</div>
      <div class="stats">
        <div class="stat"><div class="l">P(success)</div><div class="v">{p['p_success']:.0%}</div></div>
        <div class="stat"><div class="l">P(fit, target league)</div><div class="v">{p['p_fit_cal']:.0%}</div></div>
        <div class="stat"><div class="l">Minutes, last 12m</div><div class="v">{int(p['minutes_365']):,}</div></div>
        <div class="stat"><div class="l">Rank among eligible</div><div class="v">top {max(1, round(100 - p['objective_pct'])):.0f}%</div></div>
      </div>
      {range_bar(p)}
      {real}
      <a class="src" href="{esc(p['url'])}" target="_blank">Source: Transfermarkt profile ↗</a>
    </div>"""


def alt_card(p, i) -> str:
    return f"""<div class="alt"><span class="tag grey">Alternative {i}</span>
      <div class="n" style="margin-top:8px">{esc(p['name'])}</div>
      <div class="m">{p['age']} · {esc(p['club_name'])} · {money(p['value_eur'])}</div>
      <div class="r"><span>P(success)</span><b>{p['p_success']:.0%}</b></div>
      <div class="r"><span>P(fit)</span><b>{p['p_fit_cal']:.0%}</b></div>
      <div class="r"><span>2y median</span><b>{money(p['value_2y_p50'])}</b></div>
      <a class="src" href="{esc(p['url'])}" target="_blank">Transfermarkt ↗</a></div>"""


def chart_theme(ch):
    return (ch.configure(background="transparent")
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor=INK2, titleColor=INK2, gridColor=GRID, domainColor=GRID, tickColor=GRID,
                            labelFont="Inter", titleFont="Inter", labelFontSize=12, titleFontSize=12)
            .configure_legend(labelColor=INK2, titleColor=INK2, labelFont="Inter")
            .configure_title(color="#eaf0ec", font="Inter", fontSize=15, anchor="start"))


# ---------- header ----------
spend = con.execute("select coalesce(sum(cost_usd),0) from runs").fetchone()[0]
pending = con.execute("select count(*) from queue where status='pending'").fetchone()[0]
n_mand = con.execute("select count(*) from mandates where active=1").fetchone()[0]
n_runs = con.execute("select count(*) from runs").fetchone()[0]
st.markdown(f"""<div class="hero"><div><h1>⚽ Recruitment Decision Agent</h1>
  <div class="sub">Natural language → formal problem → optimization → backtested decision. Real Transfermarkt data, every number cited.</div></div></div>
  <div class="kpis">
   <div class="kpi"><div class="l">Agent clock</div><div class="v">{agent.clock():%d %b %Y}</div></div>
   <div class="kpi"><div class="l">Waiting for your approval</div><div class="v">{pending}</div></div>
   <div class="kpi"><div class="l">Standing mandates</div><div class="v">{n_mand}</div></div>
   <div class="kpi"><div class="l">LLM spend · {n_runs} runs</div><div class="v">${spend:.4f}</div></div>
  </div>""", unsafe_allow_html=True)

ask_t, queue_t, mand_t, log_t, eval_t = st.tabs(
    ["🔎  Ask", f"📥  Approvals ({pending})", "📌  Mandates", "📜  Audit log", "📊  Does it work?"])

# ---------- ask ----------
with ask_t:
    a, b = st.columns([4, 1.3])
    text = a.text_input("What do you need?", "we need a left back under 3M€ who fits LaLiga")
    as_of = b.date_input("Decide as of", agent.clock(), min_value=date(2017, 7, 1), max_value=engine.LATEST,
                         help="A past date is an honest backtest: the agent only sees data known on that day.")
    if st.button("Decide", type="primary"):
        with st.spinner("Formalizing → scoring every eligible player → solving the MILP → writing the memo"):
            st.session_state.memo, _ = agent.ask(text, as_of)
        st.rerun()  # refresh header counters
    memo = st.session_state.get("memo")
    if memo:
        spec = memo["spec"]
        st.markdown(f"""<div class="pipe">
          <div class="step done">① <b>Formalized</b> by LLM</div>
          <div class="step done">② <b>{memo['eligible']}</b> eligible players scored</div>
          <div class="step done">③ <b>MILP</b> solved · top-5 optima</div>
          <div class="step done">④ <b>Memo</b> grounded in the numbers</div>
          <div class="step">data as of <b>{memo['as_of']}</b></div></div>""", unsafe_allow_html=True)
        if not memo["picks"]:
            st.warning("No player satisfies every constraint. Relax the budget, age or fit threshold.")
        else:
            realized = memo["as_of"] <= date(2024, 6, 1)
            left, right = st.columns([1.25, 1])
            with left:
                for i, p in enumerate(memo["picks"]):
                    st.markdown(player_card(p, realized, "Recommended signing" if i == 0 else f"Signing {i + 1}"),
                                unsafe_allow_html=True)
            with right:
                st.markdown("#### The decision, explained")
                st.markdown(f'<div class="memo">{esc(memo["explanation"])}</div>', unsafe_allow_html=True)
                tr = memo.get("track_record")
                if tr:
                    st.caption(f"Track record of this objective, 2018–2023 backtest: {tr['success']:.0%} of picks held "
                               f"their value and played ≥900 min ({tr['decisions']} decisions).")
            alts = [x[0] for x in memo["alternatives"]][:4]
            if alts:
                st.markdown("#### Next-best options")
                for col, (i, p) in zip(st.columns(len(alts)), enumerate(alts, 1)):
                    col.markdown(alt_card(p, i), unsafe_allow_html=True)
            l2, r2 = st.columns([1.25, 1])
            with l2:
                st.markdown("#### The problem the agent actually solved")
                st.markdown(f'<div class="formula">{esc(memo["formulation"])}</div>', unsafe_allow_html=True)
            with r2:
                st.markdown("#### Assumptions it made")
                for s in spec.assumptions or ["none"]:
                    st.markdown(f"- {s}")

# ---------- approvals ----------
with queue_t:
    items = con.execute("select * from queue where status='pending' order by id desc").fetchall()
    if not items:
        st.info("Nothing waiting. Save a mandate and advance the clock — the agent proposes candidates on its own.")
    for it in items:
        p = json.loads(it["payload"])
        with st.container(border=True):
            if it["kind"] == "candidate":
                pl = p["player"]
                st.markdown(f'<span class="tag">New candidate</span><span class="tag grey">{esc(p["mandate"])}</span>'
                            f'<div class="pname" style="font-size:1.35rem">{esc(pl["name"])} '
                            f'<span class="pmeta">· {esc(pl["club_name"])} · {money(pl["value_eur"])}</span></div>'
                            f'<div class="why">Why now: {esc(p["reason"])} · data as of {p["as_of"]}</div>',
                            unsafe_allow_html=True)
                c1, c2 = st.columns([1, 1.3])
                c1.markdown(f"""<div class="alt"><div class="r"><span>P(success)</span><b>{pl['p_success']:.0%}</b></div>
                    <div class="r"><span>P(fit, target league)</span><b>{pl['p_fit_cal']:.0%}</b></div>
                    <div class="r"><span>Minutes, last 12m</span><b>{int(pl['minutes_365']):,}</b></div>
                    <div class="r"><span>2y value (80%)</span><b>{money(pl['value_2y_p10'])}–{money(pl['value_2y_p90'])}</b></div>
                    <div class="r"><span>Representative</span><b>{esc(pl.get('agent_name') or 'unknown → club')}</b></div>
                    <a class="src" href="{esc(pl['url'])}" target="_blank">Transfermarkt ↗</a></div>""",
                            unsafe_allow_html=True)
                draft = c2.text_area("Outreach draft — nothing is sent until you approve. Edit freely.", p["draft"],
                                     key=f"d{it['id']}", height=170)
            else:
                st.markdown(f'<span class="tag">Shortlist</span><div class="why">{esc(it["title"])}</div>'
                            f'<div class="why">Approving turns this request into a standing mandate the agent re-runs every week.</div>',
                            unsafe_allow_html=True)
                draft = None
            a, b, _ = st.columns([1, 1, 5])
            if a.button("✅ Approve", key=f"a{it['id']}", type="primary"):
                agent.decide_item(it["id"], "approved", edited_draft=draft if draft != p.get("draft") else None)
                st.rerun()
            if b.button("✖ Reject", key=f"r{it['id']}"):
                agent.decide_item(it["id"], "rejected")
                st.rerun()

# ---------- mandates ----------
with mand_t:
    st.markdown(f'<div class="why">Agent clock: <b>{agent.clock():%d %b %Y}</b>. In production a cron runs every morning '
                f'(<code>python -m agent.scheduler live</code>). For the demo we replay real weeks of football history '
                f'(<code>python -m agent.scheduler replay 2025-05-01</code>) or step manually:</div>', unsafe_allow_html=True)
    a, b, c = st.columns(3)
    if a.button("⏩ Advance one week & run", type="primary"):
        with st.spinner("Re-running every mandate on that week's data…"):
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
        seen = pd.read_sql("select name as player, first_seen, verdict from seen where mandate_id=?", con, params=(m["id"],))
        with st.container(border=True):
            st.markdown(f'<span class="tag{"" if m["active"] else " grey"}">{"active" if m["active"] else "paused"}</span>'
                        f'<b style="font-size:1.1rem">{esc(m["text"])}</b>'
                        f'<div class="why">Memory — every player already put in front of you, and your verdict. '
                        f'Rejected players are never proposed again.</div>', unsafe_allow_html=True)
            st.dataframe(seen, hide_index=True, width="stretch")
            if st.button("Pause" if m["active"] else "Resume", key=f"m{m['id']}"):
                con.execute("update mandates set active=1-active where id=?", (m["id"],))
                con.commit()
                st.rerun()

# ---------- audit log ----------
with log_t:
    runs = pd.read_sql("select id, datetime(started,'unixepoch') started, trigger, input, status, "
                       "cost_usd, round(ended-started,1) seconds from runs order by id desc", con)
    st.dataframe(runs, hide_index=True, width="stretch",
                 column_config={"cost_usd": st.column_config.NumberColumn("cost (USD)", format="$%.5f")})
    if len(runs):
        rid = st.selectbox("Inspect run — every tool call, LLM call and decision", runs.id)
        ev = pd.read_sql("select datetime(ts,'unixepoch') ts, kind, name, ms, cost_usd, payload "
                         "from events where run_id=? order by id", con, params=(int(rid),))
        st.dataframe(ev, hide_index=True, width="stretch",
                     column_config={"cost_usd": st.column_config.NumberColumn("cost (USD)", format="$%.6f")})

# ---------- evaluation ----------
with eval_t:
    bt = json.loads(engine.BACKTEST.read_text())
    st.markdown(f"### {bt['decisions']:,} decisions per strategy, replayed over summers {bt['years'][0]}–{bt['years'][-1]}")
    st.markdown('<div class="why">Every mandate decided with models trained only on what was known that summer, '
                'then graded on what actually happened. <b>Success</b> = held market value after 2 years '
                '<b>and</b> played ≥900 minutes the next season.</div>', unsafe_allow_html=True)
    s = pd.DataFrame(bt["summary"])
    names = {"agent": "Agent", "youngest": "Youngest eligible", "most_minutes": "Most minutes", "most_expensive": "Most expensive"}

    def bars(obj, field, title, fmt):
        d = s[s.objective == obj].assign(who=lambda x: x.who.map(names)).sort_values(field, ascending=False)
        base = alt.Chart(d, title=title).encode(
            y=alt.Y("who:N", sort=None, title=None, axis=alt.Axis(labelFontSize=13, labelPadding=8, labelLimit=220)),
            x=alt.X(f"{field}:Q", title=None, axis=alt.Axis(format=fmt, grid=True, tickCount=4),
                    scale=alt.Scale(domain=[0, float(d[field].max()) * 1.18])),
            tooltip=[alt.Tooltip("who:N", title="Strategy"), alt.Tooltip(f"{field}:Q", format=fmt, title=title)])
        b = base.mark_bar(cornerRadiusEnd=4, height=22).encode(
            color=alt.condition(alt.datum.who == "Agent", alt.value(ACCENT), alt.value(MUTED)))
        t = base.mark_text(align="left", dx=6, color="#eaf0ec", font="Inter", fontSize=13, fontWeight=600).encode(
            text=alt.Text(f"{field}:Q", format=fmt))
        return chart_theme((b + t).properties(height=190))

    c1, c2 = st.columns(2)
    c1.altair_chart(bars("balanced", "success", "Signings that worked (balanced objective)", ".0%"), width="stretch")
    c2.altair_chart(bars("resale_value", "median_mult", "Median value multiple after 2 years (resale objective)", ".2f"),
                    width="stretch")

    fc = bt["fit_calibration"]
    cal = pd.DataFrame(fc["bins"])
    pts = alt.Chart(cal).mark_line(color="#3987e5", strokeWidth=2, point=alt.OverlayMarkDef(size=90, filled=True)).encode(
        x=alt.X("predicted:Q", title="Predicted P(plays ≥900 min after the move)", scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format=".0%")),
        y=alt.Y("actual:Q", title="What actually happened", scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format=".0%")),
        tooltip=[alt.Tooltip("predicted:Q", format=".0%"), alt.Tooltip("actual:Q", format=".0%"), alt.Tooltip("n:Q", format=",")])
    diag = alt.Chart(pd.DataFrame({"x": [0, 1], "y": [0, 1]})).mark_line(color=MUTED, strokeDash=[4, 4], strokeWidth=1.5).encode(x="x:Q", y="y:Q")
    lab = alt.Chart(pd.DataFrame({"x": [0.62], "y": [0.86], "t": ["perfectly calibrated"]})).mark_text(
        color=INK2, font="Inter", fontSize=12, angle=0).encode(x="x:Q", y="y:Q", text="t:N")
    lab2 = alt.Chart(cal.tail(1).assign(t="fit model")).mark_text(color="#3987e5", font="Inter", fontSize=12, dx=10, dy=22).encode(
        x="predicted:Q", y="actual:Q", text="t:N")
    l, r = st.columns([1.2, 1])
    l.altair_chart(chart_theme((diag + pts + lab + lab2).properties(
        height=330, title=f"Fit model on {fc['n']:,} real, held-out transfers")), width="stretch")
    with r:
        auc = fc["auc_on_real_movers"]
        pr = engine.BACKTEST.parent / "parse_results.json"
        acc = json.loads(pr.read_text())["field_accuracy"] if pr.exists() else None
        pv = bt["paired_vs_youngest"]["balanced"]
        st.markdown(f"""<div class="kpis" style="grid-template-columns:1fr 1fr">
          <div class="kpi"><div class="l">Fit model AUC</div><div class="v">{auc['fit_model']:.2f}</div><div class="why">vs {auc['minutes_last_12m']:.2f} for "played a lot last year"</div></div>
          <div class="kpi"><div class="l">80% value interval</div><div class="v">{bt['interval_80_coverage']:.0%}</div><div class="why">actual coverage (target 80%)</div></div>
          <div class="kpi"><div class="l">NL → spec accuracy</div><div class="v">{acc:.0%}</div><div class="why">20 requests, EN / ES / PT</div></div>
          <div class="kpi"><div class="l">Vs "youngest" heuristic</div><div class="v">{pv['success_diff']:+.1%}</div><div class="why">success, paired — not significant</div></div>
        </div>""", unsafe_allow_html=True)
        st.markdown('<div class="why"><b>Honest reading.</b> The agent crushes naive scouting heuristics; against a smart '
                    'one ("youngest player who fits") the edge is small. High-confidence fit predictions are over-confident '
                    '(says 90%, happens 77%) — the memo uses the calibrated numbers.</div>', unsafe_allow_html=True)
