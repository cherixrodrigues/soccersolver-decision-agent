"""Reverse mode (AgentSolver): "I represent this player — which clubs fit him and can afford him?"

Same point-in-time data and fit model as the club-side agent, roles swapped. For a player at date t, every club in
the covered leagues gets:
  p_fit     P(he plays >= 900 min after moving into that club's league)   (fit model, calibrated)
  need      1 - share of the role's league minutes already covered by the squad (0 = role fully covered);
            the role includes equivalent positions (a 3-5-2 wing-back covers left-back)
  upgrade   his market value vs that incumbent's
  can_pay   the club paid at least 70% of his value for one player in the last 3 years (real transfer fees)
score = p_fit * (0.5 + 0.5 * need) * (1 if can_pay else 0.25), ranked.

Evaluation (python -m agent.reverse): for players who really moved, where did their actual destination rank?
"""
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from agent import data, engine, store


def _clubs(s: pd.DataFrame, t: date, con) -> pd.DataFrame:
    """Clubs whose league has match data that season, with league level and the biggest fee paid in 3 years.

    Club name and league come from the clubs table: the league stored on player valuations is unreliable for
    clubs outside the covered leagues (e.g. a Chinese club tagged as Turkish)."""
    meta = con.execute("select club_id, name as club_name, domestic_competition_id as league_id from clubs").df()
    size = (s[s.club_id.notna()].assign(club_id=lambda d: d.club_id.astype(str)).groupby("club_id")
            .agg(club_value_eur=("value_eur", "sum"), club_league_games=("club_league_games", "max")).reset_index())
    clubs = meta.assign(club_id=meta.club_id.astype(str)).merge(size, on="club_id")
    clubs = clubs[clubs.club_league_games.fillna(0) > 0]  # no league games recorded -> we can't judge need
    fees = con.execute("""select to_club_id as club_id, max(transfer_fee) as max_fee_3y from transfers
                          where transfer_fee > 0 and transfer_date <= ? and transfer_date > ? - interval 1095 day
                          group by 1""", [t, t]).df()
    clubs = clubs.merge(fees.assign(club_id=fees.club_id.astype(str)), on="club_id", how="left")
    clubs["max_fee_3y"] = clubs.max_fee_3y.fillna(0)
    clubs["league_level"] = clubs.league_id.map(engine._league_levels(s))
    return clubs


# who else can play the role: a 3-5-2 wing-back is a "Left Midfield" in line-ups but covers the left-back spot
ROLE = {"Goalkeeper": ["Goalkeeper"], "Centre-Back": ["Centre-Back"],
        "Left-Back": ["Left-Back", "Left Midfield"], "Right-Back": ["Right-Back", "Right Midfield"],
        "Defensive Midfield": ["Defensive Midfield", "Central Midfield"],
        "Central Midfield": ["Central Midfield", "Defensive Midfield", "Attacking Midfield"],
        "Attacking Midfield": ["Attacking Midfield", "Central Midfield", "Second Striker"],
        "Left Midfield": ["Left Midfield", "Left Winger", "Left-Back"], "Right Midfield": ["Right Midfield", "Right Winger", "Right-Back"],
        "Left Winger": ["Left Winger", "Left Midfield"], "Right Winger": ["Right Winger", "Right Midfield"],
        "Second Striker": ["Second Striker", "Centre-Forward", "Attacking Midfield"],
        "Centre-Forward": ["Centre-Forward", "Second Striker"]}
SLOTS = {"Centre-Back": 2, "Defensive Midfield": 2, "Central Midfield": 2}  # roles usually filled by two players


def _incumbents(s: pd.DataFrame, position: str) -> pd.DataFrame:
    """Per club: how much of the role's league minutes are already covered, and by whom."""
    pos = s[s.position.isin(ROLE.get(position, [position])) & s.club_id.notna()].copy()
    pos["share"] = (pos.league_minutes_365 / (pos.club_league_games * 90)).clip(upper=1).fillna(0)
    pos["club_id"] = pos.club_id.astype(str)
    g = pos.sort_values("share", ascending=False).groupby("club_id")
    out = g.agg(coverage=("share", "sum"), incumbent=("name", "first"), incumbent_share=("share", "first"),
                incumbent_value=("value_eur", "first")).reset_index()
    out["coverage"] = out.coverage / SLOTS.get(position, 1)
    return out


def score_clubs(prow: pd.DataFrame, s: pd.DataFrame, clubs: pd.DataFrame, models) -> pd.DataFrame:
    """`prow` is the player as a one-row frame, so the model sees the same dtypes as in training."""
    player = prow.iloc[0]
    c = clubs[clubs.club_id != str(player.club_id)].merge(_incumbents(s, player.position), on="club_id", how="left")
    c["coverage"] = c.coverage.fillna(0)
    rows = pd.concat([prow] * len(c), ignore_index=True)
    c["p_fit"] = engine.calibrate_fit(pd.Series(
        models["fit"].predict_proba(engine.features(rows, c.league_level.to_numpy()))[:, 1]))
    c["need"] = 1 - c.coverage.clip(upper=1)
    c["upgrade"] = np.log((player.value_eur + 1) / (c.incumbent_value.fillna(0) + 1))
    c["can_pay"] = c.max_fee_3y >= 0.7 * player.value_eur
    c["score"] = c.p_fit * (0.5 + 0.5 * c.need) * np.where(c.can_pay, 1.0, 0.25)
    return c.sort_values("score", ascending=False).reset_index(drop=True)


def find_player(name: str, s: pd.DataFrame) -> pd.DataFrame:
    hits = s[s.name.str.contains(name, case=False, regex=False, na=False)]
    return hits.sort_values("value_eur", ascending=False)


def clubs_for(name: str, as_of: date | None = None, top: int = 10) -> dict:
    as_of = as_of or engine.LATEST
    with store.run("user", f"clubs for {name}"):
        s = engine.snap(as_of)
        with store.tool("find_player", {"name": name, "as_of": as_of}) as out:
            hits = find_player(name, s)
            out["matches"] = hits.name.head(5).tolist()
        if hits.empty:
            return {"player": None, "as_of": as_of, "matches": [], "clubs": []}
        p = hits.iloc[0]
        models = engine.train(engine.model_date(as_of))
        with store.tool("score_clubs", {"player": p["name"]}) as out:
            ranked = score_clubs(hits.iloc[[0]], s, _clubs(s, as_of, data.connect()), models)
            out["clubs_scored"] = len(ranked)
        store.log("decision", "clubs_for_player", {"player": p["name"], "top": ranked.club_name.head(top).tolist()})
    cols = ["club_id", "club_name", "league_id", "p_fit", "need", "incumbent", "incumbent_share", "upgrade",
            "can_pay", "max_fee_3y", "score"]
    return {"player": p[["player_id", "name", "age", "position", "club_name", "league_id", "value_eur",
                         "minutes_365", "url"]].to_dict(),
            "as_of": as_of, "matches": hits.name.head(5).tolist(), "clubs_scored": len(ranked),
            "clubs": ranked[cols].head(top).to_dict("records")}


def evaluate(years=range(2018, 2024)) -> dict:
    """For real summer movers into covered leagues: rank of the club they actually joined (lower is better)."""
    con = data.connect()
    rows = []
    for y in years:
        t = date(y, 6, 1)
        s, models = engine.snap(t), engine.train(engine.model_date(t))
        clubs = _clubs(s, t, con)
        moves = con.execute("""select distinct player_id, to_club_id from transfers
                               where transfer_date between ? and ? and from_club_id <> to_club_id""",
                            [date(y, 6, 1), date(y, 9, 15)]).df()
        movers = s.merge(moves, on="player_id")
        movers["to_club_id"] = movers.to_club_id.astype(str)
        movers = movers[movers.to_club_id.isin(clubs.club_id) & movers.position.notna() & (movers.minutes_365 >= 900)
                        & (movers.to_club_id != movers.club_id.astype(str))]  # move already registered at t: not a prediction
        rng = np.random.default_rng(y)
        sample = movers.sample(min(200, len(movers)), random_state=y)  # ponytail: 200 movers per season keeps it ~3 min
        for i in range(len(sample)):
            p = sample.iloc[i]
            r = score_clubs(sample.iloc[[i]], s, clubs, models)
            n = len(r)
            agent_rank = int(r.index[r.club_id == p.to_club_id][0]) + 1
            # baselines: clubs with the closest squad value to his current club; random order
            cur = clubs.loc[clubs.club_id == str(p.club_id), "club_value_eur"]
            near = (r.club_value_eur - (cur.iat[0] if len(cur) else r.club_value_eur.median())).abs().rank(method="first")
            rows.append({"year": y, "n_clubs": n, "agent": agent_rank,
                         "similar_club_size": int(near[r.club_id == p.to_club_id].iat[0]),
                         "random": int(rng.integers(1, n + 1))})
        print(y, len(rows), flush=True)
    df = pd.DataFrame(rows)
    out = {"movers": len(df), "clubs_per_ranking": int(df.n_clubs.median()), "years": list(years)}
    for k in ("agent", "similar_club_size", "random"):
        out[k] = {"median_rank": float(df[k].median()), "top10": round(float((df[k] <= 10).mean()), 3),
                  "top50": round(float((df[k] <= 50).mean()), 3)}
    Path(engine.BACKTEST.parent / "reverse_eval.json").write_text(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) > 1:
        r = clubs_for(sys.argv[1], date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else None)
        print(r["player"]["name"] if r["player"] else "not found", r["matches"])
        for c in r["clubs"]:
            print(f"{c['club_name'][:26]:<26} {c['league_id']:<5} fit {c['p_fit']:.2f} need {c['need']:.2f} "
                  f"pay {'yes' if c['can_pay'] else 'no ':<3} vs {str(c['incumbent'])[:20]:<20} score {c['score']:.3f}")
    else:
        with store.run("eval", "reverse mode"):
            print(json.dumps(evaluate(), indent=2))
