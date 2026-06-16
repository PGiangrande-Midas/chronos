"""The ticker daemon — Chronos' first long-running component.

    python -m chronos.daemon

A plain loop: wake every POLL_INTERVAL seconds, read the due jobs straight from
Supabase, fire them, persist the next state. No RAM-resident plan — every tick
re-reads the table, which is exactly why a restart loses nothing. Stop it with
Ctrl-C and start it again; the schedule is still in the DB and keeps firing.

Wiring is injected: the real Supabase JobStore, the real target registry, and the
real Metis tracker. Chronos itself makes no LLM calls, so each fire's Metis run has
null cost — expected, not a bug.
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:  # corporate-proxy-friendly TLS, same as the rest of the family
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from metis import track

from . import config
from .db import JobStore
from .targets import build_registry
from .ticker import tick


def _log_events(events: list[dict]) -> None:
    for ev in events:
        if ev["fired"]:
            mark = "OK" if ev["trigger_ok"] else "FAIL"
            print(f"[chronos] FIRED [{mark}] {ev['target']} "
                  f"(job={ev['name'] or ev['job_id']}, kind={ev['kind']}) :: {ev['detail']}")
        else:
            print(f"[chronos] {ev['note'].upper()} (no fire) "
                  f"{ev['target']} (job={ev['name'] or ev['job_id']}, kind={ev['kind']})")


def run(poll_interval: int = config.POLL_INTERVAL_SECONDS,
        grace_seconds: int = config.GRACE_SECONDS) -> None:
    store = JobStore()
    registry = build_registry()
    grace = timedelta(seconds=grace_seconds)
    print(f"[chronos] daemon up. poll={poll_interval}s grace={grace_seconds}s "
          f"tz={config.TIMEZONE} targets={registry.names()}")
    while True:
        now = datetime.now(timezone.utc)
        try:
            events = tick(store, registry, track, now=now, grace=grace)
            _log_events(events)
        except Exception as exc:  # one bad tick must not kill the daemon
            print(f"[chronos] tick error: {exc}")
        time.sleep(poll_interval)


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print("\n[chronos] daemon stopped. The plan lives in Supabase — restart anytime.")
