"""How much do the held-out results depend on training randomness?

Runs elsewhere (one full dev -> calibration -> test protocol per seed, MODEL_SEED=0..4) leave
eval/seeds/test_s{N}.json; this aggregates them into eval/seeds_summary.json.
    python -m agent.seeds
"""
import json
import sys
from pathlib import Path

import pandas as pd

EVAL = Path(__file__).resolve().parent.parent / "eval"


def summarize(files: list[Path]) -> dict:
    rows, gaps = [], []
    for f in files:
        d = json.loads(f.read_text())
        seed = f.stem.split("_s")[-1]
        for r in d["summary"]:
            if r["objective"] == "balanced":
                rows.append({"seed": seed, **r})
        pv = d["paired_vs_youngest"]["balanced"]
        gaps.append({"seed": seed, "success_gap": pv["success_diff"], "ci_low": pv["success_diff_ci95"][0],
                     "ci_high": pv["success_diff_ci95"][1], "fit_auc": d["fit_calibration"]["auc_on_real_movers"]["fit_model"]})
    df, g = pd.DataFrame(rows), pd.DataFrame(gaps)
    by = df.groupby("who").agg(success_mean=("success", "mean"), success_min=("success", "min"),
                               success_max=("success", "max"), median_mult_mean=("median_mult", "mean"),
                               played_mean=("played", "mean"), decisions_mean=("decisions", "mean")).round(3)
    return {"seeds": sorted(g.seed.tolist()), "by_strategy": by.reset_index().to_dict("records"),
            "gap_vs_youngest": {"mean": round(g.success_gap.mean(), 3), "min": round(g.success_gap.min(), 3),
                                "max": round(g.success_gap.max(), 3), "per_seed": g.round(3).to_dict("records")},
            "fit_auc_mean": round(g.fit_auc.mean(), 3)}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    files = sorted((EVAL / "seeds").glob("test_s?.json"))
    out = summarize(files)
    (EVAL / "seeds_summary.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
