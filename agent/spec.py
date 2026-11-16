"""Natural language -> formal ProblemSpec. The LLM only formalizes; it never picks players."""
import json
import os
import time
from datetime import date
from typing import Literal

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field, ValidationError

from agent import store

load_dotenv()
MODEL = os.getenv("LLM_MODEL", "deepseek/deepseek-v4.1-flash")

Position = Literal["Goalkeeper", "Centre-Back", "Left-Back", "Right-Back", "Defensive Midfield",
                   "Central Midfield", "Attacking Midfield", "Left Midfield", "Right Midfield",
                   "Left Winger", "Right Winger", "Second Striker", "Centre-Forward"]
LEAGUES = {"ES1": "Spain LaLiga", "GB1": "England Premier League", "IT1": "Italy Serie A",
           "L1": "Germany Bundesliga", "FR1": "France Ligue 1", "PO1": "Portugal Liga Portugal",
           "NL1": "Netherlands Eredivisie", "BE1": "Belgium Jupiler Pro League", "TR1": "Turkey Super Lig",
           "SC1": "Scotland Premiership", "A1": "Austria Bundesliga", "C1": "Switzerland Super League",
           "DK1": "Denmark Superliga", "GR1": "Greece Super League", "RU1": "Russia Premier Liga",
           "UKR1": "Ukraine Premier Liga", "PL1": "Poland Ekstraklasa", "TS1": "Czech Chance Liga",
           "KR1": "Croatia HNL", "SER1": "Serbia Super Liga", "RO1": "Romania Superliga",
           "NO1": "Norway Eliteserien", "SE1": "Sweden Allsvenskan", "BRA1": "Brazil Serie A",
           "ARG1": "Argentina Primera", "MEX1": "Mexico Liga MX", "MLS1": "USA MLS",
           "SA1": "Saudi Pro League", "JAP1": "Japan J1", "RSK1": "South Korea K League 1",
           "AUS1": "Australia A-League"}
LeagueId = Literal[tuple(LEAGUES)]


class ProblemSpec(BaseModel):
    positions: list[Position] = Field(min_length=1, description="Acceptable positions")
    n_players: int = Field(1, ge=1, le=5, description="How many players to sign")
    budget_eur: float | None = Field(None, description="Total transfer budget in EUR for all players")
    min_age: int | None = None
    max_age: int | None = None
    target_league: LeagueId | None = Field(None, description="League the buying club plays in")
    source_leagues: list[LeagueId] = Field(default_factory=list, description="Only buy from these leagues; empty = any")
    objective: Literal["resale_value", "immediate_impact", "balanced"] = Field(
        "balanced", description="resale_value = maximize value growth; immediate_impact = maximize chance he plays now")
    min_minutes_365: int = Field(900, description="Minimum minutes played in the last 12 months")
    min_fit: float = Field(0.5, ge=0, le=1, description="Only with target_league: minimum probability the "
                           "player plays >=900 min after moving there. This is what 'fits the league' means.")
    foot: Literal["left", "right", "both"] | None = None
    as_of: date | None = Field(None, description="Decision date, only if the user names a past window")
    assumptions: list[str] = Field(default_factory=list,
                                   description="Every interpretation you made that the user did not state")


SYSTEM = f"""You formalize football recruitment requests into a JSON ProblemSpec.
Rules:
- Output only fields you can justify from the request; leave others null/default.
- "fits LaLiga" / "for a LaLiga club" -> target_league. Leagues: {json.dumps(LEAGUES)}
- "under 3M" -> budget_eur = 3000000 (total for all players).
- "young" without a number -> max_age 23, and record it in assumptions. Same for any vague term.
- "full-back" = Left-Back + Right-Back; "winger" = Left Winger + Right Winger; "striker" = Centre-Forward.
- Record every interpretation in assumptions, in English, one short sentence each.
JSON schema: {json.dumps(ProblemSpec.model_json_schema())}"""


def _client():
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("OPENROUTER_API_KEY is not set: copy .env.example to .env and add your key.")
    return OpenAI(base_url=os.getenv("LLM_BASE_URL", "https://openrouter.ai/api/v1"), api_key=key)


def parse(text: str, retries: int = 1, base: ProblemSpec | None = None) -> ProblemSpec:
    """Formalize `text`. With `base`, `text` is a follow-up ("younger", "only left-footed") applied to that spec."""
    user = text if base is None else (
        f"Current ProblemSpec:\n{base.model_dump_json()}\n\nFollow-up instruction: {text}\n"
        "Return the FULL updated ProblemSpec. Keep every field the instruction does not change. "
        "Replace assumptions with the ones that still apply plus one per change you made.")
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    for attempt in range(retries + 1):
        t0 = time.perf_counter()
        r = _client().chat.completions.create(model=MODEL, messages=msgs, temperature=0,
                                              response_format={"type": "json_object"},
                                              extra_body={"usage": {"include": True}})
        raw = r.choices[0].message.content or ""
        u = r.usage.model_dump() if r.usage else {}
        store.log("llm", "parse_spec", {"model": MODEL, "input": text, "output": raw, "attempt": attempt,
                                        "tokens": u.get("total_tokens")},
                  cost_usd=u.get("cost") or 0.0, ms=int((time.perf_counter() - t0) * 1000))
        try:
            return ProblemSpec.model_validate_json(raw)
        except ValidationError as e:
            msgs += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": f"Invalid: {e}. Return corrected JSON only."}]
    raise ValueError(f"Could not formalize request: {text!r}")


if __name__ == "__main__":
    import sys
    with store.run("cli", "spec test"):
        print(parse(sys.argv[1] if len(sys.argv) > 1 else
                    "we need a left back under 3M€ who fits LaLiga").model_dump_json(indent=2))
