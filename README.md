# Recruitment Decision Agent

**Challenge 4 · Algorithm/Solution Agent.** A sporting director types *"we need a left back under 3M€ who fits LaLiga"*.
The agent turns it into a formal optimization problem, scores every eligible player with models trained only on the
past, solves it with a MILP, explains the decision with a calibrated confidence level, and then **keeps the question
open**: every week it re-runs it and puts new candidates in an approval queue — with a drafted message to the player's
real representative that only leaves after a human approves it.

The LLM never picks a player. It translates language into maths, refines the problem in conversation ("younger",
"only left-footed"), and when a search is impossible it runs a tool-calling loop to find the smallest change that
works. The decision itself is an optimization over real Transfermarkt data, and every number links to its source.
The same engine answers the agent's question too — *"which clubs fit my player?"* — and every tool is exposed over
**MCP**, so Claude Desktop or Claude Code can use it directly.

| | |
|---|---|
| Signings that worked out* | **62%** agent vs **51%** for the best simple rule ("youngest player who fits"), on 2021–2023 seasons the model never saw — mean of 5 training runs |
| Gap to that rule | **+10 points** on average (from 0 to +17 across runs; significant in 4 of 5, a tie in 1) |
| Against rules scouts actually use | 22% for "most minutes last year", 13% for "most expensive within budget" |
| Fit model on 12,778 real held-out transfers | AUC **0.79** vs 0.73 for "he played a lot last year" |
| NL → formal spec | **100%** field accuracy on 20 requests in English, Spanish and Portuguese |
| Cost | ≈ **$0.002 per decision** (OpenRouter, DeepSeek V4.1 Flash) |

\*held market value after 2 years **and** played ≥900 minutes the next season. Every modelling choice was made on
2018–2020 and frozen before 2021–2023 was scored. Two earlier test scores were voided — one by a look-ahead leak in
the data, one by non-deterministic training — see [What failed](#what-failed).

![Decision view](docs/decision.png)
![Evaluation view](docs/evaluation.png)
![For agents view](docs/agents.png)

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

The first decision trains the models for that date (~45 s); later ones take ~5 s (cached). Measured on a clean clone: install + download + first decision ≈ 7 min (5.5 of them installing packages).

| Command | What it does |
|---|---|
| `python -m agent.server` | Control panel at http://localhost:8000: decide, approvals, standing searches, audit log, evidence |
| `python -m agent.mcp_server` | MCP server (stdio). Add it to Claude Code: `claude mcp add recruitment -- <repo>/.venv/bin/python -m agent.mcp_server` (Windows: `.venv\Scripts\python`) |
| `python -m agent.reverse "Ilya Zabarnyi" 2021-07-01` | Reverse mode: clubs that fit a player; without arguments, re-runs its validation |
| `python -m agent.scheduler replay 2025-05-01` | Proactive mode on real history: one football week every 20 s |
| `python -m agent.scheduler live` | Production mode: cron every day at 07:00 |
| `python -m agent.evaluate dev` / `test` | Backtest on the development (2018–2020) or held-out test (2021–2023) seasons, ~1 min each → `eval/backtest_{dev,test}.json` |
| `python -m agent.evaluate parse` | NL → spec test set (20 requests, ~$0.007) |
| `python -m agent.engine "<request>" 2021-07-01` | One decision from the CLI, as of any past date |
| `python -m agent.data` | Self-check: point-in-time snapshot has no future data |

---

## Architecture

```mermaid
flowchart LR
    U([Sporting director<br/>or player's agent]) -- "natural language" --> UI[Control panel<br/>FastAPI + plain HTML/JS]
    MCPC([Claude Desktop / Code]) -- MCP --> MCPS[agent/mcp_server.py]
    CRON([Scheduler<br/>cron · replay · window events]) -- tick --> ORCH
    UI -- ask / refine / approve / reject --> ORCH
    MCPS --> ORCH

    subgraph ORCH[Orchestrator · agent/agent.py]
      direction TB
      P[1 · Formalize or refine<br/>LLM → ProblemSpec] --> S[2 · Snapshot as of date<br/>no look-ahead]
      S --> M[3 · Score<br/>growth q10/q50/q90 · P success · P fit]
      M --> O[4 · Solve<br/>MILP HiGHS · top-5 optima]
      O -- infeasible --> R[Agent loop<br/>LLM calls try_relaxation ≤5×]
      R --> O
      O --> E[5 · Explain<br/>LLM grounded on numbers + guardrail]
      E --> Q[6 · Propose<br/>approval queue]
    end

    subgraph TOOLS[Tools]
      LLM[(OpenRouter LLM)]
      DB[(Transfermarkt DuckDB<br/>dcaribou · CC0)]
      ML[Point-in-time models<br/>sklearn GBMs]
      SOLV[scipy.optimize.milp]
      REV[reverse.py<br/>clubs for a player]
    end

    subgraph MEM[Persistent memory & state · SQLite]
      MAN[mandates]
      SEEN[seen players + human verdicts]
      QU[queue]
      LOG[runs · events · cost]
    end

    P -.-> LLM
    R -.-> LLM
    E -.-> LLM
    S -.-> DB
    M -.-> ML
    O -.-> SOLV
    ORCH -.-> REV
    Q --> QU
    ORCH --> LOG
    ORCH <--> SEEN
    ORCH <--> MAN
    QU -- "approved only" --> OUT[[outbox: outreach to the<br/>player's representative]]
```

| Requirement | Where |
|---|---|
| **Orchestrator** | `agent/agent.py` — `ask()`, `tick()`, `decide_item()`; each is a logged *run* |
| **Tools / MCP** | Internal: `snapshot`, `train_models`, `filter_candidates`, `milp_solve`, `try_relaxation`, `find_player`, `score_clubs`, LLM `parse_spec` / `explain` / `draft_outreach` — each call logged with args, result, latency, cost. External: `agent/mcp_server.py` exposes `decide`, `refine`, `find_relaxations`, `clubs_for_player`, `evidence`, `pending_approvals` to any MCP client |
| **Persistent memory & state** | SQLite: standing mandates; every player ever shown per mandate with the human verdict (rejected players are never proposed again); queue; clock |
| **Real proactivity** | `agent/scheduler.py`: daily cron in production; weekly replay of real history for the demo. Calendar events (window opens, deadline week) are attached to the run; a proposal is created when a player new to the mandate enters its top 3, and the reason is spelled out (e.g. market value fell >20% in 12 months) |
| **Human in the loop** | Every output is a proposal. Saving a mandate and sending outreach (the only irreversible action) happen only in `decide_item()` after *Approve*; drafts are editable |
| **Observability** | `runs` (trigger, input, status, seconds, **cost per run**) and `events` (every tool call, LLM call with tokens and cost, decision, guardrail, human verdict). Control panel → *Audit log* |
| **Evaluation** | `agent/evaluate.py`: decision backtest vs baselines, calibration on real transfers, NL test set |

### Where the LLM decides, and where it may not

LLM text cannot be backtested, and a model that "recommends" a player is a confident guess. So the LLM:

* **formalizes and refines** the problem, recording every interpretation as an explicit *assumption* and showing
  what changed on each follow-up;
* **runs a bounded agent loop when a search is infeasible** (`find_relaxations`): it chooses which relaxations to
  test with the `try_relaxation` tool (budget, age, minutes, fit threshold), reads the results and proposes at most
  three. A guardrail drops any option the loop did not actually observe working. Typical run: 5 tool calls in one
  step, ~13 s, ~$0.001;
* **writes** the memo and the outreach draft.

It never ranks players. A guardrail rejects any memo that does not name the optimizer's pick (this happened during
development: the LLM "corrected" the solver; see *What failed*).

---

## The decision model

**Formalization** (`agent/spec.py`). The request becomes a validated `ProblemSpec`: positions, number of players,
total budget, age range, target league, source leagues, foot, minimum minutes, objective, `min_fit`, and the list of
assumptions the LLM made (e.g. *"young → max age 23"*). The spec is shown to the user before anything else.

**Point-in-time snapshot** (`agent/data.py`). For a decision date *t*: last market value before *t*, value one year
earlier, career peak, minutes/goals/assists in the previous 12 months and in the 12 before that, share of the club's
league minutes played, share of appearances as a starter, the club's points per game, transfers in the last three
years, position = most frequent starting position in the previous 2 years (from line-ups, **not** the current
profile), club and league strength (sum / median of market values). Nothing dated after *t* is used — asserted in
the self-check.

**Models** (`agent/engine.py`), retrained every summer on labels observable by then:

| Model | Learns | Training data |
|---|---|---|
| Growth (3 quantile GBMs) | log(value in 2 years / value now) at q10, q50, q90 | ~54k player-seasons |
| Success (GBM classifier) | P(holds value at 2y **and** plays ≥900 min next season) | same |
| Fit (GBM classifier) | P(plays ≥900 min in the 12 months after moving into league L), using the jump in league level | ~37k real transfers |

P(fit) is mapped through the reliability curve measured on held-out transfers of the development seasons before it
is shown or used.

**Objectives.** `balanced` (default) gives equal weight to the two things a club wants: the candidate's rank by
P(success) plus his rank by expected value growth, within the eligible pool. `resale_value` maximizes expected
value growth; `immediate_impact` maximizes P(fit).

**Optimization** — binary MILP, solved with HiGHS (`scipy.optimize.milp`):

```
maximize   Σ_i objective_i · x_i                 objective ∈ {rank P(success) + rank E[growth], E[growth], P(fit)}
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

### Protocol: develop on 2018–2020, report 2021–2023 once

Grid of mandates: 8 position groups × 4 budgets (1, 3, 10, 30 M€) × 4 target leagues (LaLiga, Premier League,
Liga Portugal, Eredivisie) × 3 objectives, decided on 1 July with models trained only on earlier summers. Each
strategy picks one player from the same eligible pool (same fit constraint); outcomes come from the real data 1–2
years later.

Every choice — features, objective, calibration — was made looking only at the 2018–2020 decisions
(`eval/backtest_dev.json`), then frozen and scored on 2021–2023 (`eval/backtest_test.json`, every decision in
`eval/backtest_decisions_test.csv`). Training is deterministic (re-running seed 0 reproduces every number byte for
byte), and the whole protocol was repeated with 5 training seeds (`MODEL_SEED`, `eval/seeds/`, `python -m agent.seeds`).

### 1 · Held-out decisions, 2021–2023 (~322 mandates per strategy, mean of 5 training runs)

| Strategy | Success* (mean) | Range across runs | Played ≥900 min | Median value ×2y |
|---|---|---|---|---|
| **Agent (balanced)** | **61.5%** | 53.6–67.2% | 77.4% | **1.93×** |
| Youngest eligible | 51.1% | 46.4–54.7% | 64.5% | 1.44× |
| Most minutes last year | 21.6% | 20.2–22.9% | 88.3% | 0.50× |
| Most expensive within budget | 12.7% | 12.2–13.2% | 84.9% | 0.49× |

Paired gap to "youngest", per training run (95% bootstrap CI): +12.8 (+5.7 to +20.2), +10.6 (+3.7 to +17.8),
+16.7 (+10.1 to +23.7), +11.9 (+5.1 to +18.6), **0.0 (−6.8 to +6.8)**. Mean +10.4. The baselines move between runs
too, because the fit model decides which players are eligible for every strategy.

### 2 · How the objective was chosen (development seasons only)

| Objective, on 2018–2020 (seed 0) | Success | Median ×2y |
|---|---|---|
| downside: q10 of growth | 67.8% | 1.67× |
| **rank P(success) + rank E[growth]** (frozen) | **67.5%** | 2.00× |
| P(success) × E[growth] | 61.4% | 2.29× |
| P(success) only | 57.7% | 1.50× |
| P(fit) × E[growth] | 56.5% | 2.17× |
| E[growth] only (`resale_value`) | 55.1% | 2.17× |
| youngest eligible (rule) | 52.8% | 1.50× |

The rank-average was chosen on an earlier, non-deterministic run where it led clearly. On the deterministic re-run
it ties with the downside objective. I kept the frozen choice: switching after the test seasons had been scored would
be choosing on the test.

### 3 · Calibration on real, held-out transfers (2021–2023 movers)

| Predicted P(fit) | n | Actually played ≥900 min |
|---|---|---|
| 0–20% | 4,475 | 11.0% |
| 20–40% | 3,106 | 27.7% |
| 40–60% | 2,028 | 44.4% |
| 60–80% | 1,883 | 60.4% |
| 80–100% | 1,286 | 78.7% |

AUC 0.791 vs 0.725 for minutes played last year (seed 0; mean over 5 seeds 0.791). 80% value intervals cover 76% of
outcomes.

### 4 · Formalization test set (`eval/parse_cases.json`)

20 requests (EN/ES/PT, multi-player budgets, source-league filters, vague terms) with expected fields:
**79/79 fields correct**, total cost $0.007. I wrote these cases myself, so they may be easier than real requests.

### Honest reading

* "Success" is graded on players **where they were**: the agent's picks were never signed, so the backtest cannot
  see what a move would have done to them. The fit model is the part that is graded on real moves (AUC above).
* `immediate_impact` loses to "most minutes" on this backtest for the same reason; use it as a constraint, not as
  the objective.
* Seven objectives compared on three development seasons is a small multiple-comparison risk; the test seasons are
  the guard against it.
* High-confidence fit predictions remain optimistic (88% → 79%; 70% → 60%), so calibrated numbers are what users see.
* The margin over "youngest" depends on training randomness (0 to +17 points across five runs). The direction is
  consistent; its size is not something I would promise a client.
* Decisions overlap across mandates (the same player can win several), so the effective sample is smaller than
  ~1,000; per-year results are in `backtest_test.json`.

---

## For agents: the reverse question (AgentSolver)

`agent/reverse.py`: *"I represent this player — which clubs fit him?"* Same snapshot and fit model, roles swapped.
Every club whose league has match data that season gets: the chance he plays there (fit model), the room in his role
(share of the role's league minutes already covered — a 3-5-2 wing-back counts as cover for left-back), and whether
it has paid at least 70% of his value for one player in the last three years (real fees).

Validated on ~1,200 real summer moves 2018–2023 (weights set before evaluating, `eval/reverse_eval.json`):

| Ranking of ~240 clubs | Median position of the club he joined | In top 10 | In top 50 |
|---|---|---|---|
| **Agent** | **52** | **11%** | **49%** |
| Clubs of similar squad value | 110 | 9% | 32% |
| Random | 121 | 4% | 22% |

A shortlist to start calls, not a forecast of where he signs: wages, contracts and timing are not in public data.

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
* **League of relegated clubs.** Valuations keep a club's old league after relegation (e.g. Tondela, Feirense and
  Paços de Ferreira still tagged as Liga Portugal in 2024–25), slightly inflating those players' league level.
  Liga Portugal 2 itself is not in the dataset, so its players never reach the 900-minute filter.
* **Market values are opinions.** Transfermarkt values are community/editor estimates, updated irregularly. Using them
  both as fee proxy and as the "success" label means the agent partly learns how Transfermarkt revalues players.

### Assumptions and what breaks them

| Assumption | Breaks when |
|---|---|
| Market value ≈ fee | Selling club has leverage (long contract, rival bidders), or a free transfer |
| 900 minutes = "he played" | Goalkeepers (one starter), players signed as depth on purpose |
| "Fits league L" ≈ played after moving into L historically | The buying club is atypical for its league (a top-3 club vs a relegation side) |
| League strength = median market value | Leagues with inflated or deflated valuations (Saudi Pro League, MLS) |
| Line-up position = role | Back-three systems: a wing-back may be logged as midfield, so "room in his role" can be overstated |
| Past summers predict this summer | Shocks: COVID (2019 decisions graded in 2021 were the worst year) |

---

## What failed

* **A look-ahead leak in the public data, found late.** In `player_valuations`, `current_club_id` and
  `player_club_domestic_competition_id` are the player's club and league **today**, on every historical row
  (Jordi Alba's 2021 valuations point to Inter Miami, MLS). Club strength, team form and league level were partly
  future information, and the first test score (63% vs 49%) was produced with it. I found it while building the
  agent-side reverse mode (FC Barcelona showed no left-back), rebuilt club and league at *t* from dated facts
  (the club that last fielded him, a later registered transfer, the as-of club name), added a self-check that fails
  on the old behaviour, re-ran the development comparison (same choice) and scored the test seasons again:
  63.8% vs 48.8% on one run (see the next point for why one run is not enough). The direction survived; the fit model's AUC dropped from 0.82 to 0.79, which is how much of it
  the leak was carrying.
* **The LLM contradicted the optimizer.** The memo once recommended the runner-up because the constraint used raw
  P(fit) while the memo showed calibrated P(fit). Fixed at the root (one number everywhere) plus a guardrail that
  rejects memos not naming the solver's pick.
* **Results that changed every time I ran them.** A clean-clone install gave slightly different numbers from my
  machine with the same data. Causes: `mode()` picks an arbitrary position on ties, SQL row order is not guaranteed,
  and the gradient-boosting early-stopping split depends on row order; a slightly different fit model changes who
  is eligible for every strategy. Fixed (explicit tie-breaks, ordered queries, integer sums), verified (seed 0 re-run
  is byte-identical), and then measured instead of hidden: five training seeds. The single-run "+15 points" I had
  became "+10 on average, 0 to +17".
* **My first two objectives lost to a one-line rule.** P(fit) × growth, then a direct P(success) classifier, both
  tied or lost to "youngest player who fits". What fixed it was method, not tuning on the results: split the
  seasons into development and test, add playing-time and team-strength features, compare objectives on
  development only, freeze, score test once. The P(success) classifier alone still underperforms; it is useful as
  one of two ranks, not as the objective.
* **Over-confidence at the top.** P(fit) of ~87% happens ~79% of the time; calibrated with development-season
  curves before use.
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
* Both sides are built (club: *who should we sign?*; agent: *which clubs fit my player?*). Which one pays first, and
  should the reverse ranking learn from AgentSolver's own deal outcomes instead of public moves?
* Is 2-year value + playing time the right definition of a "good signing" for your clients, or is it sporting impact?

## Repository

```
agent/data.py       point-in-time snapshots (DuckDB SQL), source tag
agent/spec.py       NL → ProblemSpec (LLM, validated, retried, logged)
agent/engine.py     models, scoring, fit constraint, MILP, decision memo
agent/agent.py      orchestrator: ask / tick / decide_item, memory, outbox
agent/scheduler.py  cron (live) and replay proactivity
agent/store.py      SQLite state + observability (runs, events, cost)
agent/evaluate.py   backtest (dev / test seasons), calibration, NL test set
agent/reverse.py    reverse mode: clubs for a player, and its validation
agent/mcp_server.py MCP server exposing the agent's tools
agent/server.py     HTTP API for the control panel
web/                control panel: one HTML page, CSS, vanilla JS, hand-drawn SVG charts (no build step)
eval/               results checked in
```
