"""Tiny job-store CLI — create, list, pause, resume jobs.

    python -m chronos.cli list
    python -m chronos.cli add --kind one_shot --target telegram_ping --in 90 \
        --name demo --param text="Hello from Chronos"
    python -m chronos.cli add --kind recurring --target telegram_ping \
        --cron "*/2 * * * *" --param text="tick"
    python -m chronos.cli pause <job_id>
    python -m chronos.cli resume <job_id>

Chronos parses no natural language — jobs are structured (when + what). Turning
"remind me Tuesday" into one of these is Hermes' job, not Chronos'.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from .db import JobStore
from .models import Job, ONE_SHOT, RECURRING


def _parse_params(pairs: list[str]) -> dict:
    out: dict = {}
    for p in pairs or []:
        if "=" not in p:
            raise SystemExit(f"bad --param '{p}', expected key=value")
        k, v = p.split("=", 1)
        out[k] = v
    return out


def _fmt(job: Job) -> str:
    return (f"{job.id}  [{job.status:>6}] {job.kind:<9} "
            f"next={job.next_run_at.isoformat() if job.next_run_at else '-':<25} "
            f"target={job.target_name:<14} name={job.name or '-'}  sched={job.schedule}")


def cmd_add(args) -> None:
    params = _parse_params(args.param)
    if args.kind == ONE_SHOT:
        if args.in_seconds is not None:
            schedule = (datetime.now(timezone.utc) + timedelta(seconds=args.in_seconds)).isoformat()
        elif args.at:
            schedule = args.at
        else:
            raise SystemExit("one_shot needs --in <seconds> or --at <ISO timestamp>")
    else:
        if not args.cron:
            raise SystemExit("recurring needs --cron '<expr>'")
        schedule = args.cron

    job = Job(kind=args.kind, schedule=schedule, target_name=args.target,
              params=params, name=args.name, catch_up_once=args.catch_up,
              max_runs=args.max_runs)
    saved = JobStore().insert_job(job)
    print("added:")
    print(_fmt(saved))


def cmd_list(args) -> None:
    jobs = JobStore().list_jobs()
    if not jobs:
        print("(no jobs)")
        return
    for j in jobs:
        print(_fmt(j))


def cmd_pause(args) -> None:
    JobStore().set_status(args.job_id, "paused")
    print(f"paused {args.job_id}")


def cmd_resume(args) -> None:
    JobStore().set_status(args.job_id, "active")
    print(f"resumed {args.job_id}")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="chronos.cli")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="create a job")
    a.add_argument("--kind", choices=[ONE_SHOT, RECURRING], required=True)
    a.add_argument("--target", required=True, help="registered target name, e.g. telegram_ping")
    a.add_argument("--name")
    a.add_argument("--in", dest="in_seconds", type=int, help="one_shot: fire in N seconds")
    a.add_argument("--at", help="one_shot: ISO-8601 timestamp")
    a.add_argument("--cron", help="recurring: cron expression (interpreted in Europe/Berlin)")
    a.add_argument("--catch-up", dest="catch_up", action="store_true",
                   help="recurring: fire once even if a slot was missed")
    a.add_argument("--max-runs", dest="max_runs", type=int,
                   help="recurring: auto-pause after this many fires")
    a.add_argument("--param", action="append", help="key=value (repeatable)")
    a.set_defaults(func=cmd_add)

    sub.add_parser("list", help="list all jobs").set_defaults(func=cmd_list)

    pp = sub.add_parser("pause", help="pause a job")
    pp.add_argument("job_id")
    pp.set_defaults(func=cmd_pause)

    rp = sub.add_parser("resume", help="resume a job")
    rp.add_argument("job_id")
    rp.set_defaults(func=cmd_resume)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
