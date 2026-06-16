"""The pure scheduling core.

Two responsibilities, both side-effect free (no DB, no clock, no agents) so the
ticker's hardest logic is trivially testable:

1. next_run computation — cron expressions are interpreted in Europe/Berlin (Paul's
   wall clock) but every timestamp we return/store is UTC. Storing UTC and
   interpreting cron in Berlin is what keeps a "09:00" job firing at 09:00 across
   the DST boundary.
2. plan_tick — the misfire decision. Given a due job and the current time, decide
   whether to fire, what the next status is, and the next next_run_at.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from croniter import croniter

from . import config
from .models import Job, ONE_SHOT, ACTIVE, DONE


def next_run_for_recurring(cron: str, after: datetime, tz: str = config.TIMEZONE) -> datetime:
    """Next cron slot strictly after `after`, interpreting the cron in `tz`,
    returned in UTC. `after` may be naive (assumed UTC) or aware."""
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    local_after = after.astimezone(ZoneInfo(tz))
    nxt_local = croniter(cron, local_after).get_next(datetime)  # strictly > local_after
    return nxt_local.astimezone(timezone.utc)


def initial_next_run(job: Job, now: datetime) -> datetime:
    """The first next_run_at for a freshly created job."""
    if job.kind == ONE_SHOT:
        ts = datetime.fromisoformat(job.schedule)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(timezone.utc)
    return next_run_for_recurring(job.schedule, now)


@dataclass
class TickDecision:
    """What the ticker should do with one due job. Pure data — the ticker applies it."""
    fire: bool
    new_status: str
    new_next_run_at: Optional[datetime]
    note: str = ""


def plan_tick(job: Job, now: datetime, grace: timedelta) -> TickDecision:
    """Decide the fate of a job that the store already selected as due
    (status=active, next_run_at <= now). The misfire policy lives here.

    one_shot : fire if no later than `grace` ("late is better than never"); beyond
               grace it is a missed run (no fire). Either way -> done.
    recurring: never replay a backlog. A normal on-time tick (within grace) fires
               once; a slot missed beyond grace does NOT fire (no thundering herd)
               unless catch_up_once is set. Either way next_run_at jumps to the next
               future slot (coalesce).
    """
    lateness = now - job.next_run_at
    within_grace = lateness <= grace

    if job.kind == ONE_SHOT:
        if within_grace:
            return TickDecision(fire=True, new_status=DONE, new_next_run_at=None)
        return TickDecision(fire=False, new_status=DONE, new_next_run_at=None, note="missed")

    # recurring
    next_slot = next_run_for_recurring(job.schedule, now)
    if within_grace:
        return TickDecision(fire=True, new_status=ACTIVE, new_next_run_at=next_slot)
    if job.catch_up_once:
        return TickDecision(fire=True, new_status=ACTIVE, new_next_run_at=next_slot,
                            note="catch_up")
    return TickDecision(fire=False, new_status=ACTIVE, new_next_run_at=next_slot,
                        note="missed")
