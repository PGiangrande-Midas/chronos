"""The ticker — the heart of Chronos.

One wake-up is one tick(): fetch the due active jobs, apply the misfire policy
(schedule.plan_tick), fire the target through the injected registry, log every fire
as a Metis run, and persist the next state through the injected store. Everything
it touches is injected (store, registry, tracker, clock) so the daemon wires reals
and tests wire fakes.

Chronos makes no LLM calls, so each fire's Metis run carries null cost — expected,
not a bug. A failed trigger is logged and the recurring job simply runs next cycle;
v1 has no trigger retry (see docs/seams.md).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .models import Job, ACTIVE
from .schedule import plan_tick

# What Metis' validator judges a fire against. A fire is "correct" when the right
# target was invoked at the scheduled time and the trigger reported success.
FIRE_SUCCESS_CRITERIA = (
    "Chronos fired the scheduled target on time and the trigger reported success."
)


def due_jobs(jobs: list[Job], now: datetime) -> list[Job]:
    """The jobs a tick should act on: active, with a next_run_at that has arrived,
    soonest first. (The real store pushes this filter into SQL; this pure helper
    makes 'only due active jobs' testable without a DB.)"""
    ready = [
        j for j in jobs
        if j.status == ACTIVE and j.next_run_at is not None and j.next_run_at <= now
    ]
    return sorted(ready, key=lambda j: j.next_run_at)


def _fire(job: Job, registry, tracker, now: datetime) -> dict:
    """Fire one target and log it as a chronos Metis run (cost null is expected)."""
    with tracker(
        agent="chronos",
        task=f"fire target '{job.target_name}'",
        success_criteria=FIRE_SUCCESS_CRITERIA,
        input={"job_id": job.id, "target": job.target_name, "kind": job.kind,
               "params": job.params},
        tags=["chronos", job.kind],
    ) as run:
        result = registry.fire(job.target_name, job.params)
        run.set_metrics(
            job_id=job.id, target=job.target_name, kind=job.kind,
            fired_at=now.isoformat(), trigger_ok=bool(result.get("ok")),
        )
        run.set_output(result)
        if not result.get("ok"):
            run.fail(str(result.get("detail")))
    return result


def tick(store, registry, tracker, now: datetime, grace: timedelta) -> list[dict[str, Any]]:
    """Run one scheduler cycle. Returns a fire-log (one event per due job) for the
    viewer / daemon log."""
    events: list[dict[str, Any]] = []
    for job in store.fetch_due(now):
        decision = plan_tick(job, now, grace)
        result = _fire(job, registry, tracker, now) if decision.fire else None
        store.apply(job, decision, now, fired=decision.fire)
        events.append({
            "job_id": job.id,
            "name": job.name,
            "target": job.target_name,
            "kind": job.kind,
            "fired": decision.fire,
            "trigger_ok": bool(result.get("ok")) if result else None,
            "detail": result.get("detail") if result else None,
            "note": decision.note,
            "at": now.isoformat(),
        })
    return events
