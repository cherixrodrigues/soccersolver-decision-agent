"""Proactivity. Runs without anyone talking to the agent.

replay (default): the dataset is frozen at 2026-07, so we replay real history: every REPLAY_SECONDS the clock
                  advances one week and the agent re-runs every mandate on what was known that week.
live:             cron, every day at 07:00, on the latest data.

python -m agent.scheduler [replay START_DATE | live]
"""
import os
import sys
from datetime import date

from apscheduler.schedulers.blocking import BlockingScheduler

from agent import agent, engine, store


def replay_step():
    if agent.clock() >= engine.LATEST:
        print("clock reached end of data")
        return
    d = agent.advance(7)
    print(d, "->", agent.tick(d), flush=True)


def live_step():
    print(engine.LATEST, "->", agent.tick(engine.LATEST, trigger="cron"), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else "replay"
    s = BlockingScheduler()
    if mode == "replay":
        if len(sys.argv) > 2:
            store.put("clock", sys.argv[2])
        secs = int(os.getenv("REPLAY_SECONDS", "20"))
        print(f"replay from {agent.clock()}, 1 week every {secs}s")
        s.add_job(replay_step, "interval", seconds=secs, max_instances=1, coalesce=True)
    else:
        s.add_job(live_step, "cron", hour=7, max_instances=1)
    s.start()
