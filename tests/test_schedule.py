"""The pure scheduling core: timezone-correct next_run computation (cron in
Europe/Berlin, timestamps in UTC) and the misfire decision. No DB, no clock, no
agents — just math.
"""
from datetime import datetime, timezone, timedelta

from chronos.models import Job
from chronos.schedule import next_run_for_recurring, initial_next_run, plan_tick


def _utc(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


# --- next_run_for_recurring: cron interpreted in Berlin, returned in UTC ---

def test_recurring_next_run_is_utc_in_summer():
    # 09:00 Berlin in June is CEST (UTC+2) -> 07:00 UTC.
    after = _utc(2026, 6, 16, 6, 0)
    nxt = next_run_for_recurring("0 9 * * *", after)
    assert nxt == _utc(2026, 6, 16, 7, 0)
    assert nxt.tzinfo == timezone.utc


def test_recurring_next_run_respects_dst_in_winter():
    # 09:00 Berlin in January is CET (UTC+1) -> 08:00 UTC. Same cron, different
    # offset: this is why we must interpret in Berlin, not store-time.
    after = _utc(2026, 1, 15, 6, 0)
    nxt = next_run_for_recurring("0 9 * * *", after)
    assert nxt == _utc(2026, 1, 15, 8, 0)


def test_recurring_next_run_is_strictly_in_the_future():
    # If `after` sits exactly on a slot, the next slot is returned (no same-instant
    # double fire).
    after = _utc(2026, 6, 16, 7, 0)  # exactly 09:00 Berlin
    nxt = next_run_for_recurring("0 9 * * *", after)
    assert nxt == _utc(2026, 6, 17, 7, 0)


# --- initial_next_run on job creation ---

def test_initial_next_run_one_shot_is_the_iso_timestamp():
    job = Job(kind="one_shot", schedule="2026-06-16T07:00:00+00:00",
              target_name="t", params={})
    assert initial_next_run(job, now=_utc(2026, 6, 16, 6)) == _utc(2026, 6, 16, 7)


def test_initial_next_run_recurring_is_next_cron_slot():
    job = Job(kind="recurring", schedule="0 9 * * *", target_name="t", params={})
    assert initial_next_run(job, now=_utc(2026, 6, 16, 6)) == _utc(2026, 6, 16, 7)


# --- plan_tick: the misfire policy ---

GRACE = timedelta(seconds=300)


def _one_shot(next_run_at, catch_up_once=False):
    return Job(kind="one_shot", schedule="x", target_name="t", params={},
               next_run_at=next_run_at, catch_up_once=catch_up_once)


def _recurring(next_run_at, catch_up_once=False, max_runs=None, run_count=0):
    return Job(kind="recurring", schedule="0 9 * * *", target_name="t", params={},
               next_run_at=next_run_at, catch_up_once=catch_up_once,
               max_runs=max_runs, run_count=run_count)


def test_one_shot_on_time_fires_then_done():
    job = _one_shot(_utc(2026, 6, 16, 7))
    d = plan_tick(job, now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert d.fire is True
    assert d.new_status == "done"
    assert d.new_next_run_at is None


def test_one_shot_late_within_grace_still_fires():
    # Down for 4 min, came due meanwhile: late is better than never.
    job = _one_shot(_utc(2026, 6, 16, 7))
    d = plan_tick(job, now=_utc(2026, 6, 16, 7) + timedelta(seconds=240), grace=GRACE)
    assert d.fire is True
    assert d.new_status == "done"


def test_one_shot_beyond_grace_is_missed_no_fire_but_done():
    job = _one_shot(_utc(2026, 6, 16, 7))
    d = plan_tick(job, now=_utc(2026, 6, 16, 7) + timedelta(seconds=600), grace=GRACE)
    assert d.fire is False
    assert d.new_status == "done"
    assert d.note == "missed"


def test_recurring_on_time_fires_and_reschedules_to_next_future_slot():
    job = _recurring(_utc(2026, 6, 16, 7))
    d = plan_tick(job, now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert d.fire is True
    assert d.new_status == "active"
    # next slot strictly after now -> tomorrow 09:00 Berlin = 07:00 UTC
    assert d.new_next_run_at == _utc(2026, 6, 17, 7)


def test_recurring_missed_beyond_grace_coalesces_no_fire():
    # Laptop slept through several days of 09:00 slots. We do NOT replay them
    # (no thundering herd); we jump to the next future slot and do not fire.
    job = _recurring(_utc(2026, 6, 10, 7))
    now = _utc(2026, 6, 16, 6)  # well past many slots, before today's 07:00 UTC slot
    d = plan_tick(job, now=now, grace=GRACE)
    assert d.fire is False
    assert d.new_status == "active"
    assert d.note == "missed"
    assert d.new_next_run_at == _utc(2026, 6, 16, 7)  # today's upcoming slot


def test_recurring_missed_with_catch_up_once_fires_exactly_once():
    job = _recurring(_utc(2026, 6, 10, 7), catch_up_once=True)
    now = _utc(2026, 6, 16, 6)
    d = plan_tick(job, now=now, grace=GRACE)
    assert d.fire is True
    assert d.new_status == "active"
    assert d.new_next_run_at == _utc(2026, 6, 16, 7)


# --- run limit: recurring auto-pauses after max_runs fires ---

def test_recurring_fire_increments_run_count_and_stays_active_below_limit():
    job = _recurring(_utc(2026, 6, 16, 7), max_runs=3, run_count=0)
    d = plan_tick(job, now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert d.fire is True
    assert d.new_run_count == 1
    assert d.new_status == "active"


def test_recurring_auto_pauses_when_run_count_reaches_max_runs():
    # 3rd fire (run_count 2 -> 3) hits the limit: fire this one, then pause.
    job = _recurring(_utc(2026, 6, 16, 7), max_runs=3, run_count=2)
    d = plan_tick(job, now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert d.fire is True
    assert d.new_run_count == 3
    assert d.new_status == "paused"


def test_recurring_missed_does_not_increment_run_count():
    # A coalesced (non-firing) slot must not count toward the limit.
    job = _recurring(_utc(2026, 6, 10, 7), max_runs=3, run_count=1)
    d = plan_tick(job, now=_utc(2026, 6, 16, 6), grace=GRACE)
    assert d.fire is False
    assert d.new_run_count == 1
    assert d.new_status == "active"


def test_recurring_without_limit_never_pauses_itself():
    job = _recurring(_utc(2026, 6, 16, 7), run_count=99)
    d = plan_tick(job, now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert d.fire is True
    assert d.new_status == "active"
