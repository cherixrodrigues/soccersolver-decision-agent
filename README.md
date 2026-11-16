# Recruitment Decision Agent

**Challenge 4 · Algorithm/Solution Agent.** A sporting director types *"we need a left back under 3M€ who fits LaLiga"*.
The agent turns it into a formal optimization problem, scores every eligible player with models trained only on the
past, solves it with a MILP, explains the decision with a calibrated confidence level, and then **keeps the question
open**: every week it re-runs it and puts new candidates in an approval queue — with a drafted message to the player's
real representative that only leaves after a human approves it.

The LLM never picks a player. It translates language into maths and maths back into language. The decision is made by
optimization over real Transfermarkt data, and every number links to its source.

| | |
|---|---|
| Decisions backtested | **2,031** mandates × 4 strategies, summers 2018–2023, zero look-ahead |
| Signings that worked* | **53.8%** agent vs 31.8% "most minutes" vs 26.1% "most expensive" |
| Fit model on 20,118 real transfers | AUC **0.79** vs 0.73 for "he played a lot last year" |
| NL → formal spec | **100%** field accuracy on 20 requests in English, Spanish and Portuguese |
| Cost | ≈ **$0.002 per decision** (OpenRouter, DeepSeek V4.1 Flash) |

\*held market value after 2 years **and** played ≥900 minutes the next season. Full results and caveats in
[Evaluation](#evaluation) — including where the agent does **not** beat a simple heuristic.

![Decision view](docs/decision.png)
![Evaluation view](docs/evaluation.png)

---

## Run it (< 10 minutes)

Requires Python 3.11+ and an [OpenRouter](https://openrouter.ai) key (any OpenAI-compatible model works).

```bash
git clone <this repo> && cd soccersolver-decision-agent
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m agent.download                             # 210 MB public dataset, ~1 min
cp .env.example .env                                 # put your OPENROUTER_API_KEY in .env
python -m agent.server                               # http://localhost:8000
```

The first decision trains the models for that date (~45 s); later ones take ~5 s (cached). Measured on a clean clone: install + download + first decision ≈ 6 min.

| Command | What it does |
|---|---|
| `python -m agent.server` | Control panel at http://localhost:8000: decide, approvals, standing searches, audit log, evidence |
| `python -m agent.scheduler replay 2025-05-01` | Proactive mode on real history: one football week every 20 s |
| `python -m agent.scheduler live` | Production mode: cron every day at 07:00 |
| `python -m agent.evaluate backtest` | Re-runs the full backtest (~2 min) → `eval/backtest.json` |
| `python -m agent.evaluate parse` | NL → spec test set (20 requests, ~$0.007) |
| `python -m agent.engine "<request>" 2021-07-01` | One decision from the CLI, as of any past date |
| `python -m agent.data` | Self-check: point-in-time snapshot has no future data |

---

## Architecture

```mermaid
flowchart LR
    U([Sporting director]) -- "natural language" --> UI[Control panel<br/>FastAPI + plain HTML/JS]
    CRON([Scheduler<br/>cron · replay · window events]) -- tick --> ORCH
    UI -- ask / approve / edit / reject --> ORCH

    subgraph ORCH[Orchestrator · agent/agent.py]
      direction TB
      P[1 · Formalize<br/>LLM → ProblemSpec] --> S[2 · Snapshot as of date<br/>no look-ahead]
      S --> M[3 · Score<br/>growth q10/q50/q90 · P success · P fit]
      M --> O[4 · Solve<br/>MILP HiGHS · top-5 optima]
      O --> E[5 · Explain<br/>LLM grounded on numbers + guardrail]
      E --> Q[6 · Propose<br/>approval queue]
    end

    subgraph TOOLS[Tools]
      LLM[(OpenRouter LLM)]
      DB[(Transfermarkt DuckDB<br/>dcaribou · CC0)]
      ML[Point-in-time models<br/>sklearn GBMs]
      SOLV[scipy.optimize.milp]
    end

    subgraph MEM[Persistent memory & state · SQLite]
      MAN[mandates]
      SEEN[seen players + human verdicts]
      QU[queue]
      LOG[runs · events · cost]
    end

    P -.-> LLM
    E -.-> LLM
    S -.-> DB
    M -.-> ML
    O -.-> SOLV
    Q --> QU
    ORCH --> LOG
    ORCH <--> SEEN
    ORCH <--> MAN
    QU -- "approved only" --> OUT[[outbox: outreach to the<br/>player's representative]]
```

| Requirement | Where |
|---|---|
| **Orchestrator** | `agent/agent.py` — `ask()`, `tick()`, `decide_item()`; each is a logged *run* |
| **Tools** | `snapshot`, `train_models`, `filter_candidates`, `milp_solve`, LLM `parse_spec` / `explain` / `draft_outreach` — each call logged with args, result, latency, cost (`agent/store.py: tool()`) |
| **Persistent memory & state** | SQLite: standing mandates; every player ever shown per mandate with the human verdict (rejected players are never proposed again); queue; clock |
| **Real proactivity** | `agent/scheduler.py`: daily cron in production; weekly replay of real history for the demo. Calendar events (window opens, deadline week) are attached to the run; a proposal is created when a player new to the mandate enters its top 3, and the reason is spelled out (e.g. market value fell >20% in 12 months) |
| **Human in the loop** | Every output is a proposal. Saving a mandate and sending outreach (the only irreversible action) happen only in `decide_item()` after *Approve*; drafts are editable |
| **Observability** | `runs` (trigger, input, status, seconds, **cost per run**) and `events` (every tool call, LLM call with tokens and cost, decision, guardrail, human verdict). Control panel → *Audit log* |
| **Evaluation** | `agent/evaluate.py`: decision backtest vs baselines, calibration on real transfers, NL test set |

### Why an LLM only at the edges

LLM text cannot be backtested, and a model that "recommends" a player is a confident guess. So the LLM does the two
things it is good at — parsing intent (with every interpretation recorded as an explicit *assumption*) and writing a
memo — and the decision is a reproducible optimization. A guardrail rejects any memo that does not name the
optimizer's pick (this happened during development: the LLM "corrected" the solver; see *What failed*).

---

## The decision model

**Formalization** (`agent/spec.py`). The request becomes a validated `ProblemSpec`: positions, number of players,
total budget, age range, target league, source leagues, foot, minimum minutes, objective, `min_fit`, and the list of
assumptions the LLM made (e.g. *"young → max age 23"*). The spec is shown to the user before anything else.

**Point-in-time snapshot** (`agent/data.py`). For a decision date *t*: last market value before *t*, value one year
earlier, career peak, minutes/goals/assists in the previous 12 months, position = most frequent starting position in
the previous 2 years (from line-ups, **not** the current profile), club and league strength (sum / median of market
values). Nothing dated after *t* is used — asserted in the self-check.

**Models** (`agent/engine.py`), retrained every summer on labels observable by then:

| Model | Learns | Training data |
|---|---|---|
| Growth (3 quantile GBMs) | log(value in 2 years / value now) at q10, q50, q90 | ~54k player-seasons |
| Success (GBM classifier) | P(holds value at 2y **and** plays ≥900 min next season) | same |
| Fit (GBM classifier) | P(plays ≥900 min in the 12 months after moving into league L), using the jump in league level | ~37k real transfers |

P(fit) is mapped through the reliability curve measured on held-out transfers before it is shown or used.

**Optimization** — binary MILP, solved with HiGHS (`scipy.optimize.milp`):

```
maximize   Σ_i objective_i · x_i                 objective ∈ {P(success), E[value multiple], P(fit)}
subject to Σ_i x_i = n_players
           Σ_i value_i · x_i ≤ budget            market value as fee proxy (see Sources)
           P_fit,i ≥ min_fit   for selected i     "fits the target league" made explicit (default 0.5)
           x_i ∈ {0,1} over eligible players      position, age, minutes, source league, foot
```

The solver returns the optimum plus the next four distinct optima (no-good cuts), so the memo always shows what
you give up. With `n_players > 1` the shared budget makes it a real knapsack.

**Confidence level** shown with every decision: calibrated P(fit), P(success), the 80% interval for the value in two
years, the rank among eligible players, and the backtest track record of the chosen objective.

---

## Evaluation

### 1 · Decision backtest (`eval/backtest.json`, every decision in `eval/backtest_decisions.csv`)

Grid of mandates: 8 position groups × 4 budgets (1, 3, 10, 30 M€) × 4 target leagues (LaLiga, Premier League,
Liga Portugal, Eredivisie) × 3 objectives, decided on 1 July of 2018–2023 with models trained only on earlier
summers. Each strategy picks one player from the same eligible pool (same fit constraint); outcomes come from
the real data 1–2 years later.

| Strategy (objective: balanced) | Success* | Played ≥900 min | Median value ×2y |
|---|---|---|---|
| **Agent** | **53.8%** | **78.0%** | 1.30× |
| Youngest eligible | 53.6% | 69.3% | 1.50× |
| Most minutes last year | 31.8% | 87.7% | 0.68× |
| Most expensive within budget | 26.1% | 76.1% | 0.65× |

With the `resale_value` objective the agent's median multiple is 1.50× and its picks land at the 75th percentile of
realised value growth among eligible players (random = 50).

### 2 · Calibration on real, held-out transfers

| Predicted P(fit) | n | Actually played ≥900 min |
|---|---|---|
| 0–20% | 7,348 | 10.8% |
| 20–40% | 4,202 | 29.3% |
| 40–60% | 3,301 | 44.7% |
| 60–80% | 2,927 | 61.4% |
| 80–100% | 2,340 | 76.9% |

AUC 0.794 vs 0.731 for minutes played last year. 80% value intervals cover 74% of outcomes.

### 3 · Formalization test set (`eval/parse_cases.json`)

20 requests (EN/ES/PT, multi-player budgets, source-league filters, vague terms) with expected fields:
**79/79 fields correct**, total cost $0.007.

### Honest reading

* The agent beats the heuristics scouts actually use (most minutes, most expensive) by 22–28 points of success.
* Against the **strongest naive heuristic** — "youngest player who fits" — success is a **statistical tie**
  (paired difference +0.1 pt, 95% CI includes 0). The agent trades value upside for playing time (78% vs 69%
  played). The real edge is the fit model, which improves *every* strategy once it is a constraint
  ("youngest" rose from 49% to 54% success when the fit constraint was added).
* The growth model mostly learns age. Adding value momentum and distance-to-peak moved it by <1 point.
* The `immediate_impact` objective cannot be graded by this backtest: players in the backtest did not move. It is
  graded where it can be — on real movers (AUC above).
* Decisions overlap across mandates (the same player can win several), so the effective sample is smaller than
  2,031; per-year results are in `backtest.json`.

---

## Sources (rule zero: no mock data)

| Data | Source | Used for |
|---|---|---|
| Market values (656k), transfers (175k), appearances (1.9M), line-ups (3.2M), players, clubs, competitions | Transfermarkt via [dcaribou/transfermarkt-datasets](https://github.com/dcaribou/transfermarkt-datasets), CC0, commit `e44f186` | everything |

Every player shown links to his Transfermarkt profile; every snapshot row carries the dataset commit.

### Where sources disagree

* **Market value ≠ fee.** On 14,978 paid transfers since 2015, fee / Transfermarkt value has median **0.93** but an
  interquartile range of **0.51–1.50**, and **81%** of all transfers are free. The budget constraint uses market
  value; a real offer can easily be 50% above it.
* **Position.** The profile position is today's; line-ups say what the player actually played. The agent uses
  line-ups and falls back to the profile only when a player has no starts.
* **Market values are opinions.** Transfermarkt values are community/editor estimates, updated irregularly. Using them
  both as fee proxy and as the "success" label means the agent partly learns how Transfermarkt revalues players.

### Assumptions and what breaks them

| Assumption | Breaks when |
|---|---|
| Market value ≈ fee | Selling club has leverage (long contract, rival bidders), or a free transfer |
| 900 minutes = "he played" | Goalkeepers (one starter), players signed as depth on purpose |
| "Fits league L" ≈ played after moving into L historically | The buying club is atypical for its league (a top-3 club vs a relegation side) |
| League strength = median market value | Leagues with inflated or deflated valuations (Saudi Pro League, MLS) |
| Past summers predict this summer | Shocks: COVID (2019 decisions graded in 2021 were the worst year) |

---

## What failed

* **The LLM contradicted the optimizer.** The memo once recommended the runner-up because the constraint used raw
  P(fit) while the memo showed calibrated P(fit). Fixed at the root (one number everywhere) plus a guardrail that
  rejects memos not naming the solver's pick.
* **Fixed objective after seeing results.** The first balanced objective (P(fit) × growth) lost to "youngest";
  I replaced it with a direct P(success) model. That is a researcher degree of freedom on the same backtest —
  stated here so you can discount it.
* **Over-confidence at the top.** Raw P(fit) of 90% happens 77% of the time; now calibrated, but the calibration
  curve comes from the same backtest years.
* **Platform friction.** PuLP ships no CBC solver for Windows ARM → switched to `scipy.optimize.milp` (HiGHS),
  one dependency fewer. Two SQLite connections in one process deadlocked on approval → single connection + WAL.
* **Data freshness.** The public dataset stopped updating on 2026-07-06, so live mode runs on that date and the
  proactive demo replays real 2025 weeks.

## With one more month

1. **Event data** (StatsBomb open data / Wyscout) for style-based fit: a left back for a possession team is not the
   one for a low block. Today "fit" is league level, not tactical fit.
2. **Contract status point-in-time** — the single strongest price driver, missing here because the dataset only has
   today's contract.
3. **Fee model** trained on the 15k paid transfers, replacing value as fee proxy, plus wage cost.
4. **Squad-level optimization**: plug the buyer's current squad (minutes by position, ages) into the MILP so the
   objective is marginal improvement, not player quality.
5. **Learn from the human**: approve/reject verdicts already stored → re-rank with a preference model per club.
6. **Live feed** (API-Football / Transfermarkt changes) so events are real-time instead of replayed.

## Open questions

* What does SoccerSolver's xTV predict that market value doesn't? It is the natural replacement for the growth model
  and the fee proxy.
* Who is the user: a sporting director (one mandate, deep) or an agency (many players, reverse question:
  *which clubs fit my player?* — same engine with roles swapped, suited to AgentSolver)?
* Is 2-year value + playing time the right definition of a "good signing" for your clients, or is it sporting impact?

## Repository

```
agent/data.py       point-in-time snapshots (DuckDB SQL), source tag
agent/spec.py       NL → ProblemSpec (LLM, validated, retried, logged)
agent/engine.py     models, scoring, fit constraint, MILP, decision memo
agent/agent.py      orchestrator: ask / tick / decide_item, memory, outbox
agent/scheduler.py  cron (live) and replay proactivity
agent/store.py      SQLite state + observability (runs, events, cost)
agent/evaluate.py   backtest, calibration, NL test set
agent/server.py     HTTP API for the control panel
web/                control panel: one HTML page, CSS, vanilla JS, hand-drawn SVG charts (no build step)
eval/               results checked in
```
