"use strict";
// Control panel. No framework: hash routes -> render functions that write into #view.

const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
// async renders must not paint over a page the user already left
const here = (r) => (location.hash.slice(1) || "decide") === r;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (v) => v == null ? "–" : v >= 1e6 ? `€${(v / 1e6).toFixed(1)}M` : `€${Math.round(v / 1e3)}k`;
const pct = (v, d = 0) => v == null ? "–" : `${(v * 100).toFixed(d)}%`;
const day = (iso) => iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "–";
const ordinal = (n) => n + (["th", "st", "nd", "rd"][(n % 100 - 20) % 10] || ["th", "st", "nd", "rd"][n % 100] || "th");
const LEAGUES = { ES1: "LaLiga", GB1: "Premier League", IT1: "Serie A", L1: "Bundesliga", FR1: "Ligue 1", PO1: "Liga Portugal",
  NL1: "Eredivisie", BE1: "Belgian Pro League", TR1: "Süper Lig", SC1: "Scottish Premiership", A1: "Austrian Bundesliga",
  C1: "Swiss Super League", DK1: "Danish Superliga", GR1: "Greek Super League", RU1: "Russian Premier League",
  UKR1: "Ukrainian Premier League", PL1: "Ekstraklasa", TS1: "Czech First League", KR1: "Croatian HNL", SER1: "Serbian SuperLiga",
  RO1: "Romanian SuperLiga", NO1: "Eliteserien", SE1: "Allsvenskan", BRA1: "Brasileirão", ARG1: "Argentine Primera",
  MEX1: "Liga MX", MLS1: "MLS", SA1: "Saudi Pro League", JAP1: "J1 League", RSK1: "K League 1", AUS1: "A-League" };
const league = (id) => LEAGUES[id] || id || "–";

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) {
    let msg = `Request failed (${r.status}).`;
    try { msg = (await r.json()).detail || msg; } catch { /* keep default */ }
    throw new Error(msg);
  }
  return r.json();
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.remove("show"), 3200);
}

async function refreshBar() {
  const s = await api("/api/state");
  $("#clock").textContent = day(s.clock);
  $("#pending-count").textContent = s.pending || "";
  return s;
}

// ---------------------------------------------------------------- pitch (the one bold element)
const SPOTS = { // x, y on a 68 x 105 pitch, attacking upwards
  "Goalkeeper": [34, 97, "GK"], "Centre-Back": [34, 84, "CB"], "Left-Back": [9, 78, "LB"], "Right-Back": [59, 78, "RB"],
  "Defensive Midfield": [34, 69, "DM"], "Central Midfield": [34, 57, "CM"], "Left Midfield": [8, 54, "LM"],
  "Right Midfield": [60, 54, "RM"], "Attacking Midfield": [34, 43, "AM"], "Left Winger": [10, 30, "LW"],
  "Right Winger": [58, 30, "RW"], "Second Striker": [34, 26, "SS"], "Centre-Forward": [34, 15, "CF"] };

function pitch(position) {
  const [x, y, code] = SPOTS[position] || [34, 52, "?"];
  const stripes = Array.from({ length: 7 }, (_, i) => `<rect x="0" y="${i * 15}" width="68" height="7.5" fill="var(--turf-2)"/>`).join("");
  const l = 'fill="none" stroke="#e9f1ea" stroke-width=".45"';
  return `<svg class="pitch" viewBox="-3 -3 74 111" role="img" aria-label="Pitch diagram: plays ${esc(position)}">
    <rect x="-3" y="-3" width="74" height="111" fill="var(--turf)"/>${stripes}
    <rect x="0" y="0" width="68" height="105" ${l}/>
    <line x1="0" y1="52.5" x2="68" y2="52.5" ${l}/><circle cx="34" cy="52.5" r="9.15" ${l}/>
    <rect x="13.85" y="0" width="40.3" height="16.5" ${l}/><rect x="24.85" y="0" width="18.3" height="5.5" ${l}/>
    <rect x="13.85" y="88.5" width="40.3" height="16.5" ${l}/><rect x="24.85" y="99.5" width="18.3" height="5.5" ${l}/>
    <path d="M26.7 16.5 A9.15 9.15 0 0 0 41.3 16.5 M26.7 88.5 A9.15 9.15 0 0 1 41.3 88.5" ${l}/>
    <g class="dot">
      <circle cx="${x}" cy="${y}" r="4.6" fill="#fff" stroke="var(--turf-ink)" stroke-width=".8"/>
      <text x="${x}" y="${y + 1.25}" text-anchor="middle" font-family="Barlow Condensed" font-weight="700" font-size="3.6" fill="var(--turf-ink)">${code}</text>
    </g></svg>`;
}

// value now -> 80% interval and median in two years, on one scale
function valueScale(p) {
  const top = Math.max(p.value_2y_p90, p.value_eur) * 1.06, W = 600, X = (v) => 8 + (v / top) * (W - 16);
  const lo = X(p.value_2y_p10), hi = X(p.value_2y_p90), med = X(p.value_2y_p50), now = X(p.value_eur);
  const near = Math.abs(med - now) < 90;
  return `<div class="scale"><svg viewBox="0 0 ${W} 62" role="img" aria-label="Value now ${money(p.value_eur)}, expected in two years ${money(p.value_2y_p50)}, 80% range ${money(p.value_2y_p10)} to ${money(p.value_2y_p90)}">
      <line x1="8" x2="${W - 8}" y1="30" y2="30" stroke="var(--line)" stroke-width="2"/>
      <rect x="${lo}" y="24" width="${hi - lo}" height="12" rx="6" fill="var(--turf)" opacity=".22"/>
      <line x1="${now}" x2="${now}" y1="18" y2="42" stroke="var(--ink)" stroke-width="2.5"/>
      <line x1="${med}" x2="${med}" y1="18" y2="42" stroke="var(--turf)" stroke-width="3"/>
      <text x="${now}" y="12" text-anchor="${near ? "end" : "middle"}" dx="${near ? -4 : 0}" font-size="13" fill="var(--ink)">Price now ${money(p.value_eur)}</text>
      <text x="${med}" y="58" text-anchor="${near ? "start" : "middle"}" font-size="13" font-weight="600" fill="var(--turf-ink)">Expected in 2 years ${money(p.value_2y_p50)}</text>
    </svg><p>8 in 10 similar players ended between ${money(p.value_2y_p10)} and ${money(p.value_2y_p90)}.</p></div>`;
}

// ---------------------------------------------------------------- Decide
let lastMemo = null;

async function renderDecide() {
  const s = await refreshBar();
  if (!here("decide")) return;
  view.innerHTML = `
    <h1 class="page-title">Who should we sign?</h1>
    <p class="lede">Describe the need the way you would to your head of recruitment. The agent turns it into an optimisation problem, solves it over every eligible player, and tells you how sure it is.</p>
    <form class="ask" id="ask">
      <label class="q"><span class="sr-only">What do you need?</span>
        <input type="text" id="q" value="${esc(lastMemo?.request || "we need a left back under 3M€ who fits LaLiga")}" autocomplete="off"></label>
      <label>Decide as of <input type="date" id="asof" value="${s.clock}" min="2017-07-01" max="${s.latest}"></label>
      <button class="primary" id="go">Decide</button>
    </form>
    <p class="hint">Pick a past date to replay history honestly: the agent only sees what was known that day, and you can check what happened next.</p>
    <div id="result"></div>`;
  $("#ask").addEventListener("submit", decide);
  if (lastMemo) drawMemo(lastMemo);
}

// one place that shows progress while the agent works, then draws the new memo
async function work(steps, call) {
  const out = $("#result");
  document.querySelectorAll("#ask button, #result button").forEach((b) => (b.disabled = true));
  let i = 0;
  out.innerHTML = `<p class="working" id="working">${steps[0]}</p>`;
  const timer = setInterval(() => { i = Math.min(i + 1, steps.length - 1); $("#working") && ($("#working").textContent = steps[i]); }, 2200);
  try {
    lastMemo = await call();
    drawMemo(lastMemo);
    refreshBar();
  } catch (err) {
    out.innerHTML = `<div class="empty">${esc(err.message)}</div>`;
  } finally {
    clearInterval(timer);
    document.querySelectorAll("#ask button").forEach((b) => (b.disabled = false));
  }
}

const DECIDE_STEPS = ["Reading your request…", "Scoring every eligible player…", "Solving the optimisation…", "Writing the decision memo…"];

function decide(e) {
  e.preventDefault();
  const text = $("#q").value, as_of = $("#asof").value || null;
  work(DECIDE_STEPS, () => api("/api/ask", { text, as_of }));
}

function refineMemo(e) {
  e.preventDefault();
  const m = lastMemo, instruction = $("#refine-q").value;
  work(["Updating the problem…", "Scoring every eligible player…", "Solving the optimisation…", "Writing the decision memo…"],
    () => api("/api/refine", { spec: m.spec, instruction, request: m.request, as_of: m.as_of }));
}

async function relax() {
  const m = lastMemo, box = $("#relax");
  box.innerHTML = `<p class="working">Testing the smallest changes that would make this possible…</p>`;
  try {
    const opts = await api("/api/relax", { spec: m.spec, as_of: m.as_of });
    box.innerHTML = opts.length ? `<p>The agent tested several changes. These ones work, smallest first:</p>
      <div class="relax-options">${opts.map((o, i) => `<button data-opt="${i}"><b>${esc(o.label)}</b><span>${esc(o.why)}</span></button>`).join("")}</div>`
      : `<p>No small change made this search feasible. Try a different position or a much larger budget.</p>`;
    box.querySelectorAll("[data-opt]").forEach((b) => b.addEventListener("click", () => {
      const o = opts[+b.dataset.opt];
      work(DECIDE_STEPS, () => api("/api/decide_spec", { spec: o.spec, label: `${m.request} → ${o.label}`, as_of: m.as_of }));
    }));
    refreshBar();
  } catch (err) { box.innerHTML = `<p>${esc(err.message)}</p>`; }
}

const FIELD = { budget_eur: "Budget", max_age: "Maximum age", min_age: "Minimum age", positions: "Positions", foot: "Foot",
  target_league: "Target league", source_leagues: "Buy from", objective: "Goal", min_fit: "Minimum chance he plays",
  min_minutes_365: "Minimum minutes last year", n_players: "Players to sign" };
const show = (k, v) => v == null || (Array.isArray(v) && !v.length) ? "any" : k === "budget_eur" ? money(v)
  : k === "min_fit" ? pct(v) : k === "target_league" ? league(v) : Array.isArray(v) ? v.map((x) => LEAGUES[x] || x).join(", ") : String(v).replaceAll("_", " ");
const changesLine = (m) => m.changes && Object.keys(m.changes).length ? `<p class="changed">What changed: ${
  Object.entries(m.changes).map(([k, [a, b]]) => `${FIELD[k] || k} <s>${esc(show(k, a))}</s> ${esc(show(k, b))}`).join("; ")}.</p>` : "";

function drawMemo(m) {
  const out = $("#result");
  if (!out) return;
  if (!m.picks.length) {
    out.innerHTML = `${changesLine(m)}<div class="empty"><p>No player meets every constraint on ${day(m.as_of)}.</p>
      <div id="relax"><button class="primary" id="relax-go">Find the smallest change that works</button></div></div>`;
    $("#relax-go").addEventListener("click", relax);
    return;
  }
  const p = m.picks[0];
  const rank = Math.max(1, Math.round((100 - p.objective_pct) / 100 * m.eligible) + 1);
  const options = [p, ...m.alternatives.map((a) => a[0])];
  const after = m.realized_available && p.value_2y != null ? `
    <div class="after"><h3>What happened next</h3>
      <p>Two years later he was valued at <b>${money(p.value_2y)}</b> (${(p.value_2y / p.value_eur).toFixed(2)}× the price) and played <b>${Math.round(p.minutes_next || 0).toLocaleString("en")}</b> minutes in the following twelve months.</p></div>` : "";
  const tr = m.track_record;
  out.innerHTML = `
    ${changesLine(m)}
    <article class="sheet">
      <div class="pitch-col">${pitch(p.position)}</div>
      <div>
        <p class="for">Recommended signing, decided on ${day(m.as_of)}</p>
        <h2 class="surname">${esc(p.name.split(" ").slice(-1)[0])}</h2>
        <p class="fullname">${esc(p.name)}, ${p.age}, ${esc(p.position.toLowerCase())} at ${esc(p.club_name)} (${esc(league(p.league_id))})${p.foot ? `, ${esc(p.foot)} foot` : ""}</p>
        <dl class="facts">
          <div><dt>Chance the signing works out</dt><dd>${pct(p.p_success)}<small>keeps his value and plays</small></dd></div>
          <div><dt>Chance he plays after the move</dt><dd>${pct(p.p_fit_cal)}<small>900+ minutes in ${esc(league(m.spec.target_league) || "his league")}</small></dd></div>
          <div><dt>Minutes in the last 12 months</dt><dd>${Math.round(p.minutes_365).toLocaleString("en")}</dd></div>
          <div><dt>Ranking</dt><dd>${ordinal(rank)}<small>of ${m.eligible} eligible players</small></dd></div>
        </dl>
        ${valueScale(p)}
        ${after}
        <a class="src" href="${esc(p.url)}" target="_blank" rel="noopener">Transfermarkt profile</a>
      </div>
    </article>
    <div class="cols">
      <section class="memo"><h2>Why this player</h2>
        ${m.explanation.split(/\n+/).filter(Boolean).map((t) => `<p>${esc(t)}</p>`).join("")}
        ${tr ? `<p class="note">In 2021–2023, seasons the model never saw while it was built, ${pct(tr.success)} of the agent's picks with this objective kept their value and played (${tr.decisions.toLocaleString("en")} decisions).</p>` : ""}
      </section>
      <section><h2>Options considered</h2>
        <table><thead><tr><th></th><th>Player</th><th class="num">Price</th><th class="num">Works out</th><th class="num">Plays</th><th class="num">In 2 years</th></tr></thead>
        <tbody>${options.map((o, i) => `<tr class="${i ? "" : "pick"}"><td class="rank">${i + 1}</td>
          <td><a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.name)}</a><br><span class="note">${o.age}, ${esc(o.club_name)}</span></td>
          <td class="num">${money(o.value_eur)}</td><td class="num">${pct(o.p_success)}</td><td class="num">${pct(o.p_fit_cal)}</td><td class="num">${money(o.value_2y_p50)}</td></tr>`).join("")}
        </tbody></table>
        <p class="note">Ranked by the optimiser. Source for every player: Transfermarkt, via the public transfermarkt-datasets.</p>
      </section>
    </div>
    <div class="cols stack">
      <section><h2>The problem it solved</h2><pre class="formula">${esc(m.formulation)}</pre></section>
      <section><h2>Assumptions it made</h2>
        <ul class="plain">${(m.spec.assumptions.length ? m.spec.assumptions : ["None. Everything came from your request."]).map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
        <p class="note" style="margin-top:1rem">Want the agent to keep watching this? <a href="#approvals">Save it as a standing search</a> and it re-runs every week.</p>
      </section>
    </div>
    <form class="refine" id="refine">
      <label for="refine-q">Not quite right? Tell the agent what to change.</label>
      <div><input type="text" id="refine-q" placeholder="younger, only left-footed, up to €5M…" autocomplete="off">
      <button class="primary">Refine</button></div>
    </form>`;
  $("#refine").addEventListener("submit", refineMemo);
}

// ---------------------------------------------------------------- Approvals
async function renderApprovals() {
  await refreshBar();
  const items = await api("/api/queue");
  if (!here("approvals")) return;
  view.innerHTML = `<h1 class="page-title">Approvals</h1>
    <p class="lede">Nothing leaves the desk without you. Edit any message before it goes; dismissed players are never proposed again for that search.</p>
    <div id="list">${items.length ? items.map(proposal).join("") :
      `<div class="empty">No proposals waiting. Save a standing search from a decision, then move the agent date forward one week on Standing searches.</div>`}</div>`;
  view.querySelectorAll("[data-verdict]").forEach((b) => b.addEventListener("click", onVerdict));
}

function proposal(it) {
  const p = it.payload;
  if (it.kind === "shortlist") {
    const pick = p.memo.picks[0];
    return `<div class="proposal" data-id="${it.id}">
      <div><h3>“${esc(p.text)}”</h3><p class="club">Asked on data from ${day(p.memo.as_of)}. Current answer: ${pick ? esc(pick.name) : "no eligible player"}.</p></div>
      <div><p>Save this as a standing search: every week the agent re-runs it on the newest data and brings you anyone new who enters the top three.</p>
        <div class="actions"><button class="primary" data-verdict="approved" data-id="${it.id}">Save as standing search</button>
        <button data-verdict="rejected" data-id="${it.id}">Dismiss</button></div></div></div>`;
  }
  const pl = p.player;
  return `<div class="proposal" data-id="${it.id}">
    <div>
      <h3>${esc(pl.name)}</h3>
      <p class="club">${pl.age}, ${esc(pl.club_name)}, ${money(pl.value_eur)}. For “${esc(p.mandate)}”.</p>
      <p class="why-now">${esc(p.reason)} Data as of ${day(p.as_of)}.</p>
      <dl class="mini">
        <dt>Works out</dt><dd>${pct(pl.p_success)}</dd>
        <dt>Plays after the move</dt><dd>${pct(pl.p_fit_cal)}</dd>
        <dt>Value in 2 years</dt><dd>${money(pl.value_2y_p10)} to ${money(pl.value_2y_p90)}</dd>
        <dt>Representative</dt><dd>${esc(pl.agent_name || "Unknown, so the message goes to his club")}</dd>
      </dl>
      <p><a class="src" href="${esc(pl.url)}" target="_blank" rel="noopener">Transfermarkt profile</a></p>
    </div>
    <div>
      <label for="d${it.id}">Message to ${esc(pl.agent_name || pl.club_name)}</label>
      <textarea id="d${it.id}">${esc(p.draft)}</textarea>
      <div class="actions"><button class="primary" data-verdict="approved" data-id="${it.id}">Approve and send</button>
      <button data-verdict="rejected" data-id="${it.id}">Dismiss player</button></div>
    </div></div>`;
}

async function onVerdict(e) {
  const b = e.currentTarget, id = b.dataset.id, verdict = b.dataset.verdict, draft = $(`#d${id}`)?.value;
  b.disabled = true;
  await api(`/api/queue/${id}`, { verdict, draft });
  toast(verdict === "approved" ? (draft !== undefined ? "Message sent to the outbox." : "Standing search saved.") : "Dismissed. It won't come back.");
  if (here("approvals")) renderApprovals();
}

// ---------------------------------------------------------------- Standing searches
async function renderSearches() {
  const s = await refreshBar();
  const ms = await api("/api/mandates");
  if (!here("searches")) return;
  view.innerHTML = `<h1 class="page-title">Standing searches</h1>
    <p class="lede">Each search re-runs on its own: every morning in production, or week by week through real history for this demo. New candidates go to Approvals with the reason they surfaced.</p>
    <div class="controls">
      <label>Agent date <input type="date" id="clockset" value="${s.clock}" min="2018-07-01" max="${s.latest}"></label>
      <button class="primary" id="advance">Move forward one week</button>
      <button id="runnow">Run all searches now</button>
    </div>
    ${ms.length ? ms.map((m) => `<section class="search">
      <header><h3>${esc(m.text)}</h3><span class="status ${m.active ? "on" : ""}">${m.active ? "Running weekly" : "Paused"}</span>
        <button data-toggle="${m.id}">${m.active ? "Pause" : "Resume"}</button></header>
      ${m.seen.length ? `<table><thead><tr><th>Player already shown to you</th><th>First seen</th><th>Your decision</th></tr></thead><tbody>
        ${m.seen.map((r) => `<tr><td>${esc(r.name)}</td><td>${day(r.first_seen)}</td><td class="verdict-${r.verdict}">${{ approved: "Contacted", rejected: "Dismissed", proposed: "Waiting for you", shown: "In the original answer" }[r.verdict] || esc(r.verdict)}</td></tr>`).join("")}
      </tbody></table>` : `<p class="note">Nothing proposed yet.</p>`}</section>`).join("") :
      `<div class="empty">No standing searches yet. Ask a question on Decide, then save it from Approvals.</div>`}`;
  $("#advance").addEventListener("click", () => tick({ advance_days: 7 }));
  $("#runnow").addEventListener("click", () => tick({ advance_days: 0 }));
  $("#clockset").addEventListener("change", (e) => tick({ advance_days: 0, clock: e.target.value }));
  view.querySelectorAll("[data-toggle]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/mandates/${b.dataset.toggle}/toggle`, {}); if (here("searches")) renderSearches();
  }));
}

async function tick(body) {
  view.querySelectorAll(".controls button").forEach((b) => (b.disabled = true));
  toast("Re-running every search on that week's data…");
  try {
    const r = await api("/api/tick", body);
    toast(r.created ? `${day(r.clock)}: ${r.created} new candidate${r.created > 1 ? "s" : ""} waiting in Approvals.` : `${day(r.clock)}: no new candidates this week.`);
  } catch (err) { toast(err.message); }
  if (here("searches")) renderSearches();
}

// ---------------------------------------------------------------- Audit log
async function renderAudit() {
  await refreshBar();
  const runs = await api("/api/runs");
  if (!here("audit")) return;
  const total = runs.reduce((a, r) => a + (r.cost_usd || 0), 0);
  const label = { user: "You asked", agent: "Agent loop", mcp: "Via MCP", schedule: "Scheduled run", cron: "Scheduled run", manual: "Manual run", human: "Your decision", eval: "Evaluation", cli: "Command line" };
  view.innerHTML = `<h1 class="page-title">Audit log</h1>
    <p class="lede">Every run of the agent, what triggered it, what it cost, and every step inside it. ${runs.length} runs, $${total.toFixed(4)} in language-model costs.</p>
    <div class="split"><div><table><thead><tr><th>When</th><th>Trigger</th><th>Input</th><th class="num">Seconds</th><th class="num">Cost</th></tr></thead><tbody>
      ${runs.map((r) => `<tr class="clickable" data-run="${r.id}" tabindex="0"><td>${new Date(r.started * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
        <td>${label[r.trigger] || esc(r.trigger)}${r.status === "error" ? ' <span class="verdict-rejected">failed</span>' : ""}</td><td>${esc(r.input)}</td>
        <td class="num">${r.seconds != null ? r.seconds.toFixed(1) : "–"}</td><td class="num">$${(r.cost_usd || 0).toFixed(5)}</td></tr>`).join("")}
    </tbody></table></div><div class="events" id="events"><p class="note">Select a run to see each step.</p></div></div>`;
  view.querySelectorAll("[data-run]").forEach((tr) => {
    const open = () => showRun(tr);
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (e) => e.key === "Enter" && open());
  });
}

async function showRun(tr) {
  view.querySelectorAll("[data-run]").forEach((r) => r.setAttribute("aria-selected", r === tr));
  const ev = await api(`/api/runs/${tr.dataset.run}`);
  const kind = { tool: "Tool", llm: "Language model", decision: "Decision", proposal: "Proposal", human: "Human", action: "Action",
    memory: "Memory", event: "Event", guardrail: "Guardrail", error: "Error" };
  $("#events").innerHTML = `<h2>Run ${tr.dataset.run}</h2>` + ev.map((e) => `<div class="event">
      <span class="k">${kind[e.kind] || esc(e.kind)}</span> <b>${esc(e.name.replaceAll("_", " "))}</b><span class="k">${
        [e.ms ? `${e.ms.toLocaleString("en")} ms` : "", e.cost_usd ? `$${e.cost_usd.toFixed(6)}` : ""].filter(Boolean).map((s) => `, ${s}`).join("")}</span>
      <details><summary>Details</summary><pre>${esc(JSON.stringify(e.payload, null, 2))}</pre></details></div>`).join("");
}

// ---------------------------------------------------------------- Evidence
function bars(rows, fmt, max) {
  const H = 34, W = 560, L = 150, R = 60, top = max;
  return `<svg viewBox="0 0 ${W} ${rows.length * H + 22}" role="img">
    ${[0, .25, .5, .75, 1].map((t) => `<line x1="${L + t * (W - L - R)}" x2="${L + t * (W - L - R)}" y1="0" y2="${rows.length * H}" stroke="var(--line)"/>
      <text x="${L + t * (W - L - R)}" y="${rows.length * H + 16}" text-anchor="middle">${fmt(t * top)}</text>`).join("")}
    ${rows.map((r, i) => { const w = (r.value / top) * (W - L - R); return `<g><title>${esc(r.label)}: ${fmt(r.value)}</title>
      <text class="l" x="${L - 10}" y="${i * H + 21}" text-anchor="end">${esc(r.label)}</text>
      <path d="M${L} ${i * H + 7}h${w - 4}a4 4 0 0 1 4 4v12a4 4 0 0 1-4 4h${-(w - 4)}z" fill="${r.hi ? "var(--turf)" : "#9aa59e"}"/>
      <text class="v" x="${L + w + 8}" y="${i * H + 21}">${fmt(r.value)}</text></g>`; }).join("")}
  </svg>`;
}

function calibration(bins) {
  const W = 420, H = 320, P = 58, X = (v) => P + v * (W - P - 12), Y = (v) => H - P - v * (H - P - 12);
  const ticks = [0, .25, .5, .75, 1];
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Calibration of the fit model">
    ${ticks.map((t) => `<line x1="${X(0)}" x2="${X(1)}" y1="${Y(t)}" y2="${Y(t)}" stroke="var(--line)"/>
      <text x="${P - 8}" y="${Y(t) + 4}" text-anchor="end">${t * 100}%</text>
      <text x="${X(t)}" y="${H - P + 18}" text-anchor="middle">${t * 100}%</text>`).join("")}
    <line x1="${X(0)}" y1="${Y(0)}" x2="${X(1)}" y2="${Y(1)}" stroke="#9aa59e" stroke-dasharray="5 5"/>
    <text x="${X(.52)}" y="${Y(.62)}" transform="rotate(-37 ${X(.52)} ${Y(.62)})">if predictions were perfect</text>
    <polyline fill="none" stroke="var(--turf)" stroke-width="2" points="${bins.map((b) => `${X(b.predicted)},${Y(b.actual)}`).join(" ")}"/>
    ${bins.map((b) => `<g><title>Predicted ${pct(b.predicted)}, happened ${pct(b.actual)} (${b.n.toLocaleString("en")} transfers)</title>
      <circle cx="${X(b.predicted)}" cy="${Y(b.actual)}" r="5" fill="var(--turf)" stroke="var(--paper)" stroke-width="2"/></g>`).join("")}
    <text class="l" x="${X(bins[3].predicted) + 10}" y="${Y(bins[3].actual) + 24}">fit model</text>
    <text x="${X(.5)}" y="${H - 6}" text-anchor="middle">Predicted chance he plays after the move</text>
    <text transform="translate(10 ${Y(.5)}) rotate(-90)" text-anchor="middle">What actually happened</text>
  </svg>`;
}

async function renderEvidence() {
  await refreshBar();
  const e = await api("/api/eval");
  if (!here("evidence")) return;
  const names = { agent: "The agent", youngest: "Youngest eligible", most_minutes: "Most minutes", most_expensive: "Most expensive" };
  const get = (obj, f) => e.summary.filter((r) => r.objective === obj).map((r) => ({ label: names[r.who], value: r[f], hi: r.who === "agent" }))
    .sort((a, b) => b.value - a.value);
  const sd = e.seeds;  // five independent training runs: show their mean, not one lucky run
  const fromSeeds = (f) => sd.by_strategy.map((r) => ({ label: names[r.who], value: r[f], hi: r.who === "agent" }))
    .sort((a, b) => b.value - a.value);
  const success = sd ? fromSeeds("success_mean") : get("balanced", "success");
  const mult = sd ? fromSeeds("median_mult_mean") : get("balanced", "median_mult");
  const niceMax = (rows, step) => Math.ceil(Math.max(...rows.map((r) => r.value)) / step) * step;
  const by = Object.fromEntries(success.map((r) => [r.label, r.value]));
  const by2 = Object.fromEntries(mult.map((r) => [r.label, r.value]));
  const fc = e.fit_calibration, pv = e.paired_vs_youngest.balanced;
  view.innerHTML = `<h1 class="headline">On three seasons it never saw, ${pct(by["The agent"])} of the agent's signings worked out. The best simple rule managed ${pct(by["Youngest eligible"])}.</h1>
    <p class="lede">About ${(Math.round(e.decisions / 100) * 100).toLocaleString("en")} recruitment searches, decided on 1 July 2021, 2022 and 2023 with models trained only on earlier seasons, then checked against what really happened. Every modelling choice was made on 2018–2020 and frozen before these seasons were scored. ${sd ? `Numbers are the average of ${sd.seeds.length} independent training runs, because a single run can be lucky.` : ""} A signing works out when the player keeps his market value after two years and plays at least 900 minutes the next season.</p>
    <div class="charts">
      <div class="chart"><h3>Signings that worked out</h3><p>Same searches, same eligible players, four ways to choose${sd ? `; agent range ${pct(sd.by_strategy.find((r) => r.who === "agent").success_min)}–${pct(sd.by_strategy.find((r) => r.who === "agent").success_max)} across runs` : ""}.</p>${bars(success, (v) => pct(v), niceMax(success, 0.2))}</div>
      <div class="chart"><h3>Value after two years, as a multiple of the price</h3><p>Median, for the same picks.</p>${bars(mult, (v) => `${v.toFixed(2)}×`, niceMax(mult, 0.5))}</div>
    </div>
    <div class="charts">
      <div class="chart"><h3>Does "he will play" mean he plays?</h3><p>${fc.n.toLocaleString("en")} real transfers the model never saw.</p>${calibration(fc.bins)}</div>
      <dl class="figures" style="align-self:start;margin-top:3.2rem">
        <div><dt>Predicting who plays after a move</dt><dd>${fc.auc_on_real_movers.fit_model.toFixed(2)} AUC<small>versus ${fc.auc_on_real_movers.minutes_last_12m.toFixed(2)} using minutes played last year</small></dd></div>
        <div><dt>Value ranges that held</dt><dd>${pct(e.interval_80_coverage)}<small>of outcomes fell inside the stated 80% range</small></dd></div>
        <div><dt>Requests understood correctly</dt><dd>${e.parse ? pct(e.parse.field_accuracy) : "–"}<small>20 requests in English, Spanish and Portuguese</small></dd></div>
        <div><dt>Against "youngest player who fits"</dt><dd>+${((sd ? sd.gap_vs_youngest.mean : pv.success_diff) * 100).toFixed(0)} pts<small>${sd ? `average of ${sd.seeds.length} runs, from ${sd.gap_vs_youngest.min > 0 ? "+" : ""}${(sd.gap_vs_youngest.min * 100).toFixed(0)} to +${(sd.gap_vs_youngest.max * 100).toFixed(0)}` : "more signings that worked out"}</small></dd></div>
      </dl>
    </div>
    <div class="honest"><h2>How to read this</h2>
      <p>The agent clearly beats the rules scouts fall back on. Against the strongest simple rule, take the youngest player who fits, it is ahead on average and its picks gained more value (median ${by2["The agent"].toFixed(2)}× the price against ${by2["Youngest eligible"].toFixed(2)}×) while playing more. But the margin depends on training randomness: in one of five runs it was a tie.</p>
      <p>What it does not prove: "plays after the move" is checked on players who really moved, but the success test uses players where they were, because the agent's picks were never actually signed. High-confidence predictions are still slightly optimistic (says 88%, happens 79%), so every number in a decision is calibrated first. Contract status and event data, which public data lacks, are the next step.</p>
    </div>`;
}

// ---------------------------------------------------------------- router
// ---------------------------------------------------------------- For agents (AgentSolver: reverse question)
let lastClubs = null;

async function renderAgents() {
  const s = await refreshBar();
  if (!here("agents")) return;
  view.innerHTML = `
    <h1 class="page-title">Where does my player fit?</h1>
    <p class="lede">For player representatives. Name your player and the agent ranks every club whose league it covers: where he is likely to play, where the squad has room in his role, and which clubs have already paid that kind of fee.</p>
    <form class="ask" id="clubs-form">
      <label class="q"><span class="sr-only">Player name</span>
        <input type="text" id="pname" value="${esc(lastClubs?.query || "Bjorn Meijer")}" autocomplete="off"></label>
      <label>As of <input type="date" id="pasof" value="${lastClubs?.as_of || "2022-07-01"}" min="2017-07-01" max="${s.latest}"></label>
      <button class="primary" id="pgo">Find clubs</button>
    </form>
    <div id="clubs"></div>`;
  $("#clubs-form").addEventListener("submit", findClubs);
  if (lastClubs) drawClubs(lastClubs);
}

async function findClubs(e) {
  e.preventDefault();
  const name = $("#pname").value, as_of = $("#pasof").value;
  $("#pgo").disabled = true;
  $("#clubs").innerHTML = `<p class="working">Scoring every club in the covered leagues…</p>`;
  try {
    lastClubs = await api(`/api/clubs_for?name=${encodeURIComponent(name)}&as_of=${as_of}`);
    lastClubs.query = name;
    drawClubs(lastClubs);
    refreshBar();
  } catch (err) { $("#clubs").innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
  finally { $("#pgo") && ($("#pgo").disabled = false); }
}

function drawClubs(r) {
  const out = $("#clubs");
  if (!out) return;
  if (!r.player) {
    out.innerHTML = `<div class="empty">No player called “${esc(r.query)}” had a market value in the year before ${day(r.as_of)}. Check the spelling or pick another date.</div>`;
    return;
  }
  const p = r.player, v = r.validation;
  const others = r.matches.filter((n) => n !== p.name);
  out.innerHTML = `
    <article class="sheet">
      <div class="pitch-col">${pitch(p.position)}</div>
      <div>
        <p class="for">Clubs for this player, on ${day(r.as_of)}</p>
        <h2 class="surname">${esc(p.name.split(" ").slice(-1)[0])}</h2>
        <p class="fullname">${esc(p.name)}, ${p.age}, ${esc(p.position.toLowerCase())} at ${esc(p.club_name)}, ${money(p.value_eur)}, ${Math.round(p.minutes_365).toLocaleString("en")} minutes in the last 12 months</p>
        ${others.length ? `<p class="note">Also matching: ${others.map(esc).join(", ")}. Showing the most valuable.</p>` : ""}
        <table><thead><tr><th></th><th>Club</th><th class="num">Chance he plays there</th><th>Room in his role</th><th>Has paid this kind of fee</th></tr></thead>
        <tbody>${r.clubs.map((c, i) => `<tr class="${i ? "" : "pick"}"><td class="rank">${i + 1}</td>
          <td>${esc(c.club_name)}<br><span class="note">${esc(league(c.league_id))}</span></td>
          <td class="num">${pct(c.p_fit)}</td>
          <td>${c.need >= 0.95 ? "Nobody established" : `${pct(1 - c.need)} of minutes covered`}${c.incumbent ? `<br><span class="note">most used: ${esc(c.incumbent)}</span>` : ""}</td>
          <td>${c.can_pay ? `Yes, up to ${money(c.max_fee_3y)}` : `<span class="verdict-rejected">Not in 3 years</span>${c.max_fee_3y ? `<br><span class="note">max ${money(c.max_fee_3y)}</span>` : ""}`}</td></tr>`).join("")}
        </tbody></table>
        <p class="note" style="margin-top:.8rem">Ranked from ${r.clubs_scored} clubs. Fees and minutes from Transfermarkt; <a href="${esc(p.url)}" target="_blank" rel="noopener">player profile</a>.</p>
      </div>
    </article>
    ${v ? `<div class="honest"><h2>Does this ranking mean anything?</h2>
      <p>For ${v.movers.toLocaleString("en")} players who really changed clubs between 2018 and 2023, the club they joined ranked in this list's top 50 (out of about ${v.clubs_per_ranking}) ${pct(v.agent.top50)} of the time, against ${pct(v.similar_club_size.top50)} for clubs of a similar size and ${pct(v.random.top50)} at random. Median position: ${v.agent.median_rank} versus ${v.random.median_rank} at random.</p>
      <p>It is a shortlist to start calls, not a prediction of where he signs: a move also depends on wages, contracts and timing, which public data does not show.</p></div>` : ""}`;
}

const routes = { decide: renderDecide, agents: renderAgents, approvals: renderApprovals, searches: renderSearches, audit: renderAudit, evidence: renderEvidence };
async function route() {
  const r = location.hash.slice(1) || "decide";
  document.querySelectorAll("nav a").forEach((a) =>
    a.dataset.route === r ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  try { await (routes[r] || renderDecide)(); } catch (err) { view.innerHTML = `<div class="empty">${esc(err.message)}</div>`; }
  view.focus({ preventScroll: true });
}
window.addEventListener("hashchange", route);
route();
