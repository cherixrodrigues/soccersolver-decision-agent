"""How we know it works.

1. Decision backtest: a grid of mandates decided at every summer 2018-2023 with models trained only on the past,
   scored on what really happened 1-2 years later, against naive scouting baselines.
2. Calibration: is P(fit)=0.7 right 70% of the time on real held-out movers? Do 80% value intervals cover 80%?
3. Formalization test set: NL requests -> expected spec fields (LLM accuracy).

python -m agent.evaluate [backtest|parse|all]
"""
import itertools
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from agent import engine, store
from agent.spec import ProblemSpec

OUT = Path(__file__).resolve().parent.parent / "eval"
YEARS = range(2018, 2024)  # 2y outcomes must exist before data ends (2026-06)
# model choices are made on DEV only; TEST is scored once, after the model is frozen
SPLITS = {"dev": range(2018, 2021), "test": range(2021, 2024), "all": YEARS}
POS_GROUPS = [["Left-Back"], ["Right-Back"], ["Centre-Back"], ["Defensive Midfield", "Central Midfield"],
              ["Attacking Midfield"], ["Left Winger", "Right Winger"], ["Centre-Forward"], ["Goalkeeper"]]
BUDGETS = [1e6, 3e6, 10e6, 30e6]
TARGETS = ["ES1", "GB1", "PO1", "NL1"]


def pct_rank(series: pd.Series, value: float) -> float:
    s = series.dropna()
    return float((s < value).mean() * 100 + (s == value).mean() * 50) if len(s) else np.nan


def backtest(split: str = "all"):
    years = SPLITS[split]
    suffix = "" if split == "all" else f"_{split}"
    rows, calib, cover = [], [], []
    con = engine.data.connect()
    for y in years:
        t = date(y, 7, 1)
        s = engine.snap(t)
        models = engine.train(t)
        pool = s[(s.value_eur > 0) & (s.minutes_365 >= 900)].copy()
        pool["realized_mult"] = pool.value_2y / pool.value_eur  # NaN = no valuation 2y later
        pool["played"] = pool.minutes_next >= 900
        for target in TARGETS:
            scored = engine.score(ProblemSpec(positions=["Left-Back"], target_league=target), pool.copy(), s, models)
            if target == TARGETS[0]:  # interval coverage on every player, once per year
                ok = scored.value_2y.notna()
                cover.append(((scored.value_2y >= scored.value_2y_p10) & (scored.value_2y <= scored.value_2y_p90))[ok])
            for pos, budget, obj in itertools.product(POS_GROUPS, BUDGETS, engine.OBJECTIVES):
                spec = ProblemSpec(positions=pos, budget_eur=budget, target_league=target, objective=obj)
                c = engine.fits(spec, engine.candidates(spec, scored))
                c = c[c.realized_mult.notna()]  # can only grade players we can observe 2y later
                if len(c) < 10:
                    continue
                c["objective"] = engine.OBJECTIVES[obj](c)
                picks = {"agent": c.objective.idxmax(),
                         "most_minutes": c.minutes_365.idxmax(),
                         "most_expensive": c.value_eur.idxmax(),
                         "youngest": c.sort_values(["age", "minutes_365", "player_id"], ascending=[True, False, True],
                                                     kind="stable").index[0]}
                for who, i in picks.items():
                    rows.append({"year": y, "target": target, "pos": "/".join(pos), "budget": budget,
                                 "objective": obj, "who": who, "eligible": len(c),
                                 "player": c.at[i, "name"], "url": c.at[i, "url"],
                                 "mult": c.at[i, "realized_mult"], "played": bool(c.at[i, "played"]),
                                 "pct_mult": pct_rank(c.realized_mult, c.at[i, "realized_mult"]),
                                 "pool_mult_median": c.realized_mult.median(),
                                 "pool_played_rate": c.played.mean()})
        # fit-model calibration on real movers of this summer (held out: model trained on earlier summers)
        mv = engine._mover_rows(y, con)
        p = models["fit"].predict_proba(engine.features(mv, mv.target_level))[:, 1]
        calib.append(pd.DataFrame({"year": y, "p": p, "played": mv.minutes_next >= 900,
                                   "minutes_365": mv.minutes_365.to_numpy()}))
        print(f"{y}: {len(rows)} decisions so far", flush=True)

    df = pd.DataFrame(rows)
    cal = pd.concat(calib)
    cal["bin"] = pd.cut(cal.p, [0, .2, .4, .6, .8, 1])
    rel = cal.groupby("bin", observed=True).agg(n=("p", "size"), predicted=("p", "mean"), actual=("played", "mean"))
    brier = float(((cal.p - cal.played) ** 2).mean())
    auc = {"fit_model": round(roc_auc_score(cal.played, cal.p), 3),  # vs naive "he played a lot last year"
           "minutes_last_12m": round(roc_auc_score(cal.played, cal.minutes_365), 3)}
    coverage = float(pd.concat(cover).mean())

    df["success"] = (df.mult >= 1) & df.played  # held value AND played: the signing worked
    summary = (df.groupby(["objective", "who"])
               .agg(decisions=("mult", "size"), median_mult=("mult", "median"), mean_pct=("pct_mult", "mean"),
                    beat_median=("pct_mult", lambda x: (x > 50).mean()), played=("played", "mean"),
                    success=("success", "mean"))
               .round(3))
    # paired: same mandate, agent vs the strongest naive heuristic (youngest)
    key = ["year", "target", "pos", "budget", "objective"]
    w = df.pivot_table(index=key, columns="who", values=["pct_mult", "success"])
    paired = {}
    rng = np.random.default_rng(0)
    for obj in engine.OBJECTIVES:
        sub = w.xs(obj, level="objective")
        d = (sub["pct_mult"]["agent"] - sub["pct_mult"]["youngest"]).to_numpy()
        ds = (sub["success"]["agent"] - sub["success"]["youngest"]).to_numpy()
        boot = [rng.choice(d, len(d)).mean() for _ in range(2000)]
        boot_s = [rng.choice(ds, len(ds)).mean() for _ in range(2000)]
        paired[obj] = {"pct_diff_mean": round(d.mean(), 2),
                       "pct_diff_ci95": [round(np.percentile(boot, 2.5), 2), round(np.percentile(boot, 97.5), 2)],
                       "agent_better_share": round((d > 0).mean(), 3), "tie_share": round((d == 0).mean(), 3),
                       "success_diff": round(ds.mean(), 3),
                       "success_diff_ci95": [round(np.percentile(boot_s, 2.5), 3), round(np.percentile(boot_s, 97.5), 3)]}
    by_year = df[df.who == "agent"].groupby("year").agg(mean_pct=("pct_mult", "mean"), played=("played", "mean")).round(3)
    OUT.mkdir(exist_ok=True)
    df.to_csv(OUT / f"backtest_decisions{suffix}.csv", index=False)
    result = {"decisions": int((df.who == "agent").sum()), "years": list(years), "split": split,
              "summary": summary.reset_index().to_dict("records"),
              "by_year": by_year.reset_index().to_dict("records"),
              "fit_calibration": {"brier": round(brier, 4), "n": len(cal), "auc_on_real_movers": auc,
                                  "bins": rel.reset_index().astype({"bin": str}).round(3).to_dict("records")},
              "interval_80_coverage": round(coverage, 3),
              "paired_vs_youngest": paired}
    (OUT / f"backtest{suffix}.json").write_text(json.dumps(result, indent=2))
    print(summary.to_string(), "\n\nagent by year\n", by_year.to_string())
    print(f"\nfit calibration (Brier {brier:.3f}, n={len(cal)})\n{rel.round(3).to_string()}")
    print(f"80% value interval coverage: {coverage:.1%}\nAUC on real movers: {auc}")
    return result


def parse_eval():
    from agent.spec import parse
    cases = json.loads((OUT / "parse_cases.json").read_text())
    hits, total, rows = 0, 0, []
    for case in cases:
        got = parse(case["text"]).model_dump(mode="json")
        for k, exp in case["expect"].items():
            g = got.get(k)
            ok = sorted(g) == sorted(exp) if isinstance(exp, list) else g == exp
            hits, total = hits + ok, total + 1
            if not ok:
                rows.append({"text": case["text"], "field": k, "expected": exp, "got": g})
    acc = hits / total
    (OUT / "parse_results.json").write_text(json.dumps({"field_accuracy": acc, "fields": total,
                                                        "misses": rows}, indent=2))
    print(f"field accuracy {acc:.1%} ({hits}/{total})")
    for r in rows:
        print("  MISS", r)
    return acc


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    with store.run("eval", what):
        if what in ("backtest", "all", "dev", "test"):
            backtest(what if what in SPLITS else "all")
        if what in ("parse", "all"):
            parse_eval()
