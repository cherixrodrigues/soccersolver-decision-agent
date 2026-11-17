"""Point-in-time player snapshots from Transfermarkt (dcaribou/transfermarkt-datasets, CC0).

snapshot(t) only uses rows dated <= t, so it is safe for backtests.
Outcome columns (value_2y, minutes_next) look forward and must only be used as labels.
"""
from datetime import date
from pathlib import Path

import duckdb

DB = Path(__file__).resolve().parent.parent / "data" / "transfermarkt.duckdb"
DB_URL = "https://pub-e682421888d945d684bcae8890b0ec20.r2.dev/data/transfermarkt-datasets.duckdb"


def connect():
    if not DB.exists():
        raise SystemExit(f"Missing {DB}. Run: python -m agent.download")
    return duckdb.connect(str(DB), read_only=True)


def source_tag(con) -> str:
    commit = con.execute("select commit_hash from version").fetchone()[0][:7]
    return f"Transfermarkt via dcaribou/transfermarkt-datasets@{commit} (CC0)"


SNAPSHOT_SQL = """
with
v0 as (  -- latest market value in the 400 days before t
  -- NB: player_valuations.current_club_id and player_club_domestic_competition_id hold the player's club/league
  -- of TODAY on every row (look-ahead). Only current_club_name is as-of the valuation date. Never use the ids.
  select player_id,
         arg_max(market_value_in_eur, (date, market_value_in_eur)) as value_eur,  -- (key, tiebreak): deterministic
         max(date) as value_date,
         arg_max(current_club_name, (date, current_club_name)) as club_name_at_t
  from player_valuations
  where date <= $t and date > $t - interval 400 day
  group by 1),
last_app as (  -- the club that last fielded him before t (dated fact)
  select player_id, arg_max(cast(player_club_id as varchar), (date, cast(player_club_id as varchar))) as app_club,
         max(date) as app_date
  from appearances where date <= $t and date > $t - interval 365 day group by 1),
last_move as (  -- a transfer registered after that game but before t wins
  select player_id, arg_max(cast(to_club_id as varchar), (transfer_date, cast(to_club_id as varchar))) as move_club,
         max(transfer_date) as move_date
  from transfers where transfer_date <= $t group by 1),
club_by_name as (select name, min(cast(club_id as varchar)) as club_id from clubs group by 1),
v1 as (
  select v0.*,
         case when lm.move_date > coalesce(la.app_date, date '1900-01-01') then lm.move_club
              else coalesce(la.app_club, cbn.club_id) end as club_id
  from v0
  left join last_app la using (player_id)
  left join last_move lm using (player_id)
  left join club_by_name cbn on cbn.name = v0.club_name_at_t),
v as (
  select v1.*, coalesce(c.name, v1.club_name_at_t) as club_name,
         c.domestic_competition_id as league_id   -- league of the club at t; NULL = league not covered
  from v1 left join clubs c on cast(c.club_id as varchar) = v1.club_id),
hist as (  -- momentum and peak, from history <= t only
  select player_id,
         arg_min(market_value_in_eur, (abs(datediff('day', $t - interval 365 day, date)), date, market_value_in_eur))
           filter (where date between $t - interval 500 day and $t - interval 250 day) as value_1y_ago,
         max(market_value_in_eur) as peak_value_eur
  from player_valuations where date <= $t group by 1),
a as (  -- last 365 days of play
  select player_id, sum(minutes_played) as minutes_365, count(*) as apps_365,
         sum(goals) as goals_365, sum(assists) as assists_365
  from appearances where date <= $t and date > $t - interval 365 day group by 1),
pos_n as (
  select player_id, position, count(*) as n, max(date) as last_start
  from game_lineups
  where type = 'starting_lineup' and position not in ('', 'Attack', 'Defender', 'Midfield', 'midfield')
    and date <= $t and date > $t - interval 730 day
  group by 1, 2),
pos as (  -- most frequent starting position, last 2 years; ties -> most recent, then name (mode() is not deterministic)
  select player_id, arg_max(position, (n, last_start, position)) as position from pos_n group by 1),
a_prev as (  -- the 12 months before that: playing-time trend
  select player_id, sum(minutes_played) as minutes_prev
  from appearances where date <= $t - interval 365 day and date > $t - interval 730 day group by 1),
starts as (
  select player_id, count(*) as starts_365
  from game_lineups where type = 'starting_lineup' and date <= $t and date > $t - interval 365 day group by 1),
club_form as (  -- league games and points per game of each club, last 12 months
  select cast(cg.club_id as varchar) as club_id, count(*) as club_league_games,
         round(avg(case when cg.own_goals > cg.opponent_goals then 3 when cg.own_goals = cg.opponent_goals then 1 else 0 end), 6) as club_ppg
  from club_games cg join games g using (game_id)
  where g.competition_type = 'domestic_league' and g.date <= $t and g.date > $t - interval 365 day
  group by 1),
league_mins as (  -- league minutes only, to compare with the club's league games
  select a.player_id, sum(a.minutes_played) as league_minutes_365
  from appearances a join games g using (game_id)
  where g.competition_type = 'domestic_league' and a.date <= $t and a.date > $t - interval 365 day group by 1),
moves as (
  select player_id, count(*) as moves_3y
  from transfers where transfer_date <= $t and transfer_date > $t - interval 1095 day group by 1),
-- parallel float sums are not bit-identical across runs; integer-rounded sums are
club_val as (select club_id, sum(round(value_eur)::bigint) as club_value_eur from v group by 1),
league_lvl as (select league_id, median(value_eur) as league_median_value from v group by 1),
-- labels (future): only for training / backtest scoring
fut as (
  select player_id,
         arg_min(market_value_in_eur, (abs(datediff('day', $t + interval 730 day, date)), date, market_value_in_eur)) as value_2y
  from player_valuations
  where date between $t + interval 610 day and $t + interval 850 day group by 1),
fut_min as (
  select player_id, sum(minutes_played) as minutes_next
  from appearances where date > $t and date <= $t + interval 365 day group by 1)
select p.player_id, p.name, p.url, p.foot, p.height_in_cm, p.country_of_citizenship, p.agent_name,
       datediff('year', p.date_of_birth, $t) as age,
       coalesce(pos.position, p.sub_position) as position,
       pos.position is null as position_from_profile,
       v.value_eur, v.value_date, v.club_id, v.club_name, v.league_id, hist.value_1y_ago, hist.peak_value_eur,
       coalesce(a.minutes_365, 0) as minutes_365, coalesce(a.apps_365, 0) as apps_365,
       coalesce(a.goals_365, 0) as goals_365, coalesce(a.assists_365, 0) as assists_365,
       cv.club_value_eur, ll.league_median_value,
       coalesce(a_prev.minutes_prev, 0) as minutes_prev, coalesce(starts.starts_365, 0) as starts_365,
       cf.club_league_games, cf.club_ppg, coalesce(lm.league_minutes_365, 0) as league_minutes_365,
       coalesce(moves.moves_3y, 0) as moves_3y,
       fut.value_2y, coalesce(fut_min.minutes_next, 0) as minutes_next
from v
join players p using (player_id)
left join a using (player_id)
left join a_prev using (player_id)
left join starts using (player_id)
left join club_form cf on cf.club_id = v.club_id
left join league_mins lm using (player_id)
left join moves using (player_id)
left join hist using (player_id)
left join pos using (player_id)
left join club_val cv on cv.club_id = v.club_id
left join league_lvl ll on ll.league_id = v.league_id
left join fut using (player_id)
left join fut_min using (player_id)
where p.date_of_birth is not null
order by p.player_id  -- stable row order: GBM early-stopping splits depend on it
"""


def snapshot(t: date | str, con=None):
    """All players with a market value in the 400 days before t, as a DataFrame."""
    con = con or connect()
    t = date.fromisoformat(t) if isinstance(t, str) else t
    df = con.execute(SNAPSHOT_SQL, {"t": t}).df()
    df["as_of"] = t
    df["source"] = source_tag(con)
    return df


if __name__ == "__main__":
    df = snapshot("2021-07-01")
    assert len(df) > 10_000, len(df)
    assert df["value_date"].max().date() <= date(2021, 7, 1), "leak: valuation after t"
    assert df["position"].notna().mean() > 0.95
    # club and league must be those of 2021, not today's (valuation club ids leak the future: Alba -> Inter Miami)
    alba = df[df.name == "Jordi Alba"].iloc[0]
    assert (alba.club_name, alba.league_id) == ("FC Barcelona", "ES1"), (alba.club_name, alba.league_id)
    lb = df[(df.position == "Left-Back") & (df.value_eur <= 3_000_000) & (df.league_id == "ES1")]
    print(len(df), "players;", len(lb), "LaLiga left-backs <=3M on 2021-07-01")
    print(lb.sort_values("minutes_365", ascending=False)
            [["name", "age", "club_name", "value_eur", "minutes_365", "value_2y", "url"]].head(8).to_string())
