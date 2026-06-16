"""The persistent job-store, backed by the shared Pantheon Supabase.

Persistence is the whole point of the first daemon: the plan lives in chronos_jobs,
never in RAM. Each tick reads the table fresh, so stopping and restarting the daemon
loses nothing — the jobs are still there and keep firing.

This class is the real implementation of the small store interface the ticker uses
(fetch_due + apply); unit tests swap in an in-memory fake with the same shape.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from supabase import create_client, Client

from . import config
from .models import Job
from .schedule import TickDecision, initial_next_run

# Run-limit state (max_runs / run_count) is stored under this reserved key inside the
# params jsonb, so no schema migration is needed and the target never sees it (the
# ticker fires with the clean params). Promoting it to first-class columns is a seam.
_CONTROL_KEY = "_chronos"

_cached: Optional[Client] = None


def _client() -> Client:
    global _cached
    if _cached is None:
        _cached = create_client(config.supabase_url(), config.supabase_key())
    return _cached


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _row_to_job(row: dict) -> Job:
    params = dict(row.get("params") or {})
    control = params.pop(_CONTROL_KEY, {}) or {}  # strip control out of the target payload
    return Job(
        id=row.get("id"),
        name=row.get("name"),
        kind=row["kind"],
        schedule=row["schedule"],
        target_name=row["target_name"],
        params=params,
        status=row.get("status", "active"),
        catch_up_once=bool(row.get("catch_up_once", False)),
        max_runs=control.get("max_runs"),
        run_count=int(control.get("run_count", 0)),
        next_run_at=_parse_dt(row.get("next_run_at")),
        last_run_at=_parse_dt(row.get("last_run_at")),
        created_at=_parse_dt(row.get("created_at")),
    )


def _stored_params(job: Job) -> dict:
    """The clean target params with the reserved run-limit control re-attached, as it
    is persisted in the jsonb column."""
    stored = dict(job.params or {})
    if job.max_runs is not None or job.run_count:
        stored[_CONTROL_KEY] = {"max_runs": job.max_runs, "run_count": job.run_count}
    return stored


class JobStore:
    """Supabase-backed store. The ticker only needs fetch_due + apply; the rest is
    for the CLI / daemon / viewer."""

    def __init__(self, table: str = config.JOBS_TABLE):
        self.table = table

    # --- the two methods the ticker uses ---

    def fetch_due(self, now: datetime) -> list[Job]:
        """Active jobs whose next_run_at has arrived, soonest first. Never raises —
        a transient DB error must not kill the daemon loop (it retries next tick)."""
        try:
            resp = (
                _client().table(self.table).select("*")
                .eq("status", "active")
                .lte("next_run_at", _iso(now))
                .order("next_run_at")
                .execute()
            )
            return [_row_to_job(r) for r in (resp.data or [])]
        except Exception as exc:
            print(f"[chronos] fetch_due failed: {exc}")
            return []

    def apply(self, job: Job, decision: TickDecision, now: datetime, fired: bool) -> None:
        """Persist the post-tick state: new status, the next next_run_at, and
        last_run_at when we actually fired. Mutates the in-memory job too."""
        job.status = decision.new_status
        job.next_run_at = decision.new_next_run_at
        job.run_count = decision.new_run_count
        if fired:
            job.last_run_at = now
        patch = {
            "status": decision.new_status,
            "next_run_at": _iso(decision.new_next_run_at),
            "params": _stored_params(job),  # persists the updated run_count
        }
        if fired:
            patch["last_run_at"] = _iso(now)
        try:
            _client().table(self.table).update(patch).eq("id", job.id).execute()
        except Exception as exc:
            print(f"[chronos] apply failed for job {job.id}: {exc}")

    # --- management (CLI / daemon / viewer) ---

    def insert_job(self, job: Job, now: Optional[datetime] = None) -> Job:
        now = now or datetime.now(timezone.utc)
        if job.next_run_at is None:
            job.next_run_at = initial_next_run(job, now)
        row = {
            "name": job.name,
            "kind": job.kind,
            "schedule": job.schedule,
            "target_name": job.target_name,
            "params": _stored_params(job),
            "status": job.status,
            "catch_up_once": job.catch_up_once,
            "next_run_at": _iso(job.next_run_at),
        }
        resp = _client().table(self.table).insert(row).execute()
        return _row_to_job(resp.data[0])

    def list_jobs(self) -> list[Job]:
        resp = _client().table(self.table).select("*").order("next_run_at").execute()
        return [_row_to_job(r) for r in (resp.data or [])]

    def get_job(self, job_id: str) -> Optional[Job]:
        resp = _client().table(self.table).select("*").eq("id", job_id).execute()
        rows = resp.data or []
        return _row_to_job(rows[0]) if rows else None

    def set_status(self, job_id: str, status: str) -> None:
        _client().table(self.table).update({"status": status}).eq("id", job_id).execute()
