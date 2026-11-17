"""Decision engine: point-in-time models + MILP. Everything here only sees data dated <= as_of.

growth model : quantile GBMs (q10/q50/q90) of log(value in 2y / value now)
fit model    : P(player plays >= 900 min in the 12 months after moving into league L), learned from real transfers
solver       : MILP (scipy HiGHS) maximizing the objective under budget, squad size and eligibility constraints
"""
import sys
import json
import os
from datetime import date
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from agent import data, store
from agent.spec import ProblemSpec

CACHE = data.DB.parent / "cache"
LATEST = date(2026, 7, 1)  # dataset frozen 2026-07-06
FIRST_YEAR = 2014  # lineups (positions) start 2013-07
POSITIONS = list(ProblemSpec.model_fields["positions"].annotation.__args__[0].__args__)


def snap(t: date) -> pd.DataFrame:
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"snap_{t}.parquet"
    if not f.exists():
        data.snapshot(t).to_parquet(f)
    return pd.read_parquet(f)


def features(df: pd.DataFrame, target_level: pd.Series | float | None = None) -> pd.DataFrame:
    X = pd.DataFrame({
        "age": df.age,
        "log_value": np.log1p(df.value_eur),
        "minutes_365": df.minutes_365,
        "apps_365": df.apps_365,
        "ga_per90": (df.goals_365 + df.assists_365) / np.maximum(df.minutes_365, 90) * 90,
        "log_club_value": np.log1p(df.club_value_eur.fillna(0)),
        "log_league_level": np.log1p(df.league_median_value.fillna(0)),
        "height": df.height_in_cm,
        "momentum_1y": np.log(df.value_eur / df.value_1y_ago),  # NaN if no value a year ago
        "below_peak": np.log(df.peak_value_eur / df.value_eur),
        # v2 (chosen on 2018-2020 decisions only): role in the team, trend, team strength, mobility
        "league_minutes_share": (df.league_minutes_365 / (df.club_league_games * 90)).clip(upper=1.2),
        "minutes_trend": np.log1p(df.minutes_365) - np.log1p(df.minutes_prev),
        "starts_share": df.starts_365 / np.maximum(df.apps_365, 1),
        "club_ppg": df.club_ppg,
        "moves_3y": df.moves_3y,
        "position": pd.Categorical(df.position.where(df.position.isin(POSITIONS)), categories=POSITIONS),
    })
    if target_level is not None:
        X["log_target_level"] = np.log1p(target_level)
        X["level_jump"] = X.log_target_level - X.log_league_level
    return X


def _league_levels(s: pd.DataFrame) -> pd.Series:
    return s.groupby("league_id").value_eur.median()


def _mover_rows(y: int, con) -> pd.DataFrame:
    """Players who moved into a covered league in summer y, with pre-move features and post-move minutes."""
    t = date(y, 6, 1)
    s = snap(t)
    moves = con.execute("""
        select distinct t.player_id, c.domestic_competition_id as to_league
        from transfers t join clubs c on c.club_id = t.to_club_id
        where t.transfer_date between ? and ? and t.from_club_id <> t.to_club_id
        order by 1, 2""",  # stable order: GBM early-stopping split depends on row order
                        [date(y, 6, 1), date(y, 9, 15)]).df()
    m = s.merge(moves, on="player_id")
    m["target_level"] = m.to_league.map(_league_levels(s))
    return m.dropna(subset=["target_level"])


SEED = int(os.getenv("MODEL_SEED", "0"))  # vary to measure how much results depend on training randomness


def train(as_of: date):
    """Train all models using only labels observable by as_of."""
    f = CACHE / f"models_{as_of}_s{SEED}.joblib"
    if f.exists():
        return joblib.load(f)
    con = data.connect()
    # growth: label at t+~2y must be known by as_of
    g_years = [y for y in range(FIRST_YEAR, as_of.year) if date(y + 2, 10, 30) <= as_of]
    g = pd.concat([snap(date(y, 7, 1)) for y in g_years])
    g = g[(g.value_eur > 0) & g.value_2y.notna() & (g.minutes_365 > 0)]
    Xg, yg = features(g), np.log(np.maximum(g.value_2y, 10_000) / g.value_eur)
    growth = {q: HistGradientBoostingRegressor(loss="quantile", quantile=q, max_iter=300,
                                               categorical_features="from_dtype", random_state=SEED).fit(Xg, yg)
              for q in (0.1, 0.5, 0.9)}
    # success = the business definition of a good signing: held value at 2y AND played >= 900 min next season
    success = HistGradientBoostingClassifier(max_iter=300, categorical_features="from_dtype", random_state=SEED)
    success.fit(Xg, (g.value_2y >= g.value_eur) & (g.minutes_next >= 900))
    # fit: minutes label covers 12 months after the move
    f_years = [y for y in range(FIRST_YEAR, as_of.year) if date(y + 1, 6, 1) <= as_of]
    mv = pd.concat([_mover_rows(y, con) for y in f_years])
    fit = HistGradientBoostingClassifier(max_iter=300, categorical_features="from_dtype", random_state=SEED)
    fit.fit(features(mv, mv.target_level), mv.minutes_next >= 900)
    models = {"growth": growth, "success": success, "fit": fit, "as_of": as_of,
              "n_growth": len(g), "n_fit": len(mv), "years": (g_years, f_years)}
    joblib.dump(models, f)
    return models


def candidates(spec: ProblemSpec, s: pd.DataFrame) -> pd.DataFrame:
    c = s[s.position.isin(spec.positions) & (s.value_eur > 0) & (s.minutes_365 >= spec.min_minutes_365)]
    if spec.budget_eur:
        c = c[c.value_eur <= spec.budget_eur]
    if spec.min_age:
        c = c[c.age >= spec.min_age]
    if spec.max_age:
        c = c[c.age <= spec.max_age]
    if spec.source_leagues:
        c = c[c.league_id.isin(spec.source_leagues)]
    if spec.foot:
        c = c[c.foot == spec.foot]
    return c.copy()


def score(spec: ProblemSpec, c: pd.DataFrame, s: pd.DataFrame, models) -> pd.DataFrame:
    levels = _league_levels(s)
    target = levels.get(spec.target_league) if spec.target_league else None
    tl = c.league_median_value if target is None else pd.Series(target, index=c.index)
    X = features(c)
    for q, m in models["growth"].items():
        c[f"g{int(q * 100)}"] = m.predict(X)
    c["p_fit"] = models["fit"].predict_proba(features(c, tl))[:, 1]
    c["p_success"] = models["success"].predict_proba(X)[:, 1]
    c["p_fit_cal"] = calibrate_fit(c.p_fit)
    c["value_2y_p50"] = c.value_eur * np.exp(c.g50)
    c["value_2y_p10"] = c.value_eur * np.exp(c.g10)
    c["value_2y_p90"] = c.value_eur * np.exp(c.g90)
    c["objective"] = OBJECTIVES[spec.objective](c)
    return c


def fits(spec: ProblemSpec, c: pd.DataFrame) -> pd.DataFrame:
    """"Fits the target league" as a hard constraint: calibrated P(fit) >= min_fit."""
    return c[c.p_fit_cal >= spec.min_fit] if spec.target_league else c


OBJECTIVES = {"resale_value": lambda c: np.exp(c.g50),  # expected value multiple in 2y
              "immediate_impact": lambda c: c.p_fit,  # P(plays >= 900 min after the move)
              # equal weight to the two goals, as ranks within the eligible pool (chosen on 2018-2020 only)
              "balanced": lambda c: c.p_success.rank(pct=True) + c.g50.rank(pct=True)}


def solve(spec: ProblemSpec, c: pd.DataFrame, k: int = 5) -> list[list[int]]:
    """Top-k distinct optimal squads via MILP (HiGHS) + no-good cuts.

    max  sum_i obj_i x_i
    s.t. sum_i x_i = n_players
         sum_i value_i x_i <= budget          (market value as fee proxy, see README)
         sum_{i in S_j} x_i <= n - 1          (exclude each previous solution S_j)
         x_i in {0,1}
    """
    m = len(c)
    rows = [LinearConstraint(np.ones(m), spec.n_players, spec.n_players)]
    if spec.budget_eur:
        rows.append(LinearConstraint(c.value_eur.to_numpy(), 0, spec.budget_eur))
    sols = []
    for _ in range(k):
        r = milp(-c.objective.to_numpy(), constraints=rows, integrality=np.ones(m), bounds=Bounds(0, 1))
        if r.status != 0:
            break
        pick = np.flatnonzero(r.x > 0.5)
        sols.append(list(c.index[pick]))
        cut = np.zeros(m)
        cut[pick] = 1
        rows.append(LinearConstraint(cut, 0, len(pick) - 1))
    return sols


def model_date(d: date) -> date:
    """Models are retrained once a year, at the start of the summer window."""
    return date(d.year if d >= date(d.year, 7, 1) else d.year - 1, 7, 1)


# the numbers shown to users come from the held-out TEST seasons (2021-2023), never from the dev seasons
BACKTEST = Path(__file__).resolve().parent.parent / "eval" / "backtest_test.json"


CALIBRATION = BACKTEST.with_name("backtest_dev.json")  # dev years only, so test years stay untouched


def calibrate_fit(p: pd.Series) -> pd.Series:
    """Map raw P(fit) through the reliability curve measured on held-out movers of the DEV years."""
    if not CALIBRATION.exists():
        return p
    bins = json.loads(CALIBRATION.read_text())["fit_calibration"]["bins"]
    return pd.Series(np.interp(p, [b["predicted"] for b in bins], [b["actual"] for b in bins]), index=p.index)


def track_record(objective: str) -> dict | None:
    """How picks with this objective did in the 2018-2023 backtest."""
    if not BACKTEST.exists():
        return None
    for r in json.loads(BACKTEST.read_text())["summary"]:
        if r["objective"] == objective and r["who"] == "agent":
            return r


FORMULATION = """maximize   Σ_i {obj}_i · x_i
subject to Σ_i x_i = {n}                          (players to sign)
           Σ_i value_i · x_i ≤ {budget}          (budget; market value as fee proxy)
           P(fit in target league)_i ≥ {min_fit}          ("fits the league", when a target league is given)
           x_i ∈ {{0,1}}, i ∈ eligible ({m} players: position, age, minutes ≥ {mins}{extra})
solver     HiGHS MILP (scipy), top-5 distinct optima via no-good cuts"""


def decide(spec: ProblemSpec, as_of: date | None = None, exclude: set[int] = frozenset()) -> dict:
    as_of = spec.as_of or as_of or LATEST
    with store.tool("snapshot", {"as_of": as_of}) as out:
        s = snap(as_of)
        out["players"] = len(s)
    with store.tool("train_models", {"as_of": model_date(as_of)}) as out:
        models = train(model_date(as_of))
        out.update(n_growth=models["n_growth"], n_fit=models["n_fit"])
    with store.tool("filter_candidates", spec.model_dump(mode="json") | {"excluded": len(exclude)}) as out:
        c = candidates(spec, s)
        c = c[~c.player_id.isin(exclude)]  # memory: players the user already rejected for this mandate
        out["eligible"] = len(c)
    if c.empty:
        store.log("decision", "no_candidates", {"spec": spec.model_dump(mode="json")})
        return {"spec": spec, "as_of": as_of, "picks": [], "alternatives": [], "eligible": 0}
    c = fits(spec, score(spec, c, s, models))
    if c.empty:
        store.log("decision", "no_candidates_after_fit", {"min_fit": spec.min_fit})
        return {"spec": spec, "as_of": as_of, "picks": [], "alternatives": [], "eligible": 0,
                "formulation": "", "track_record": None, "target_league_median_value": None}
    with store.tool("milp_solve", {"n": spec.n_players, "budget": spec.budget_eur}) as out:
        sols = solve(spec, c)
        out["solutions"] = len(sols)
    c["objective_pct"] = c.objective.rank(pct=True) * 100
    cols = ["player_id", "name", "age", "position", "foot", "club_name", "league_id", "value_eur", "value_date",
            "value_1y_ago", "minutes_365", "goals_365", "assists_365", "agent_name",
            "p_fit", "p_fit_cal", "p_success", "value_2y_p10", "value_2y_p50", "value_2y_p90",
            "objective", "objective_pct", "url", "source",
            "value_2y", "minutes_next"]  # last two = realized outcome, only shown in replay/backtest
    best = c.loc[sols[0], cols] if sols else c.iloc[:0][cols]
    extra = (f", leagues {spec.source_leagues}" if spec.source_leagues else "") + \
            (f", age {spec.min_age or ''}-{spec.max_age or ''}" if spec.min_age or spec.max_age else "")
    memo = {"spec": spec, "as_of": as_of, "eligible": len(c),
            "formulation": FORMULATION.format(
                obj={"resale_value": "E[value_2y/value]", "immediate_impact": "P(fit)",
                     "balanced": "[rank P(success) + rank E[growth]]"}[spec.objective],
                n=spec.n_players, budget=f"{spec.budget_eur:,.0f} €" if spec.budget_eur else "∞",
                m=len(c), mins=spec.min_minutes_365, extra=extra, min_fit=spec.min_fit if spec.target_league else "-"),
            "track_record": track_record(spec.objective),
            "target_league_median_value": float(_league_levels(s).get(spec.target_league, np.nan))
            if spec.target_league else None,
            "picks": best.to_dict("records"),
            "alternatives": [c.loc[p, cols].to_dict("records") for p in sols[1:]],
            "objective_gap": float(c.loc[sols[0], "objective"].sum() - c.loc[sols[1], "objective"].sum())
            if len(sols) > 1 else None,
            "eligible_median_objective": float(c.objective.median()),
            "models": {k: models[k] for k in ("n_growth", "n_fit", "years")}}
    store.log("decision", "picks", {"picks": [p["name"] for p in memo["picks"]], "eligible": len(c)})
    return memo


if __name__ == "__main__":
    from agent.spec import parse
    sys.stdout.reconfigure(encoding="utf-8")

    text = sys.argv[1] if len(sys.argv) > 1 else "we need a left back under 3M€ who fits LaLiga"
    as_of = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else None
    with store.run("cli", text):
        m = decide(parse(text), as_of)
    if not m["picks"]:
        sys.exit(f"as_of {m['as_of']}: no eligible player meets every constraint (budget, age, minutes, fit)")
    print(f"as_of {m['as_of']} | eligible {m['eligible']} | models {m['models']['n_growth']}/{m['models']['n_fit']}")
    for p in m["picks"] + [a[0] for a in m["alternatives"]]:
        print(f"{p['name']:<25} {p['age']:>3} {p['club_name'][:22]:<22} {p['league_id']:<5} "
              f"{p['value_eur'] / 1e6:5.1f}M fit {p['p_fit']:.2f}  2y p50 {p['value_2y_p50'] / 1e6:5.1f}M "
              f"[{p['value_2y_p10'] / 1e6:.1f}-{p['value_2y_p90'] / 1e6:.1f}]  real {p['value_2y'] and p['value_2y'] / 1e6}")
