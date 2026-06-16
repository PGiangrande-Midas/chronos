"""The ticker: the heart. One wake-up = fetch due active jobs, apply the misfire
policy, fire the target, log a Metis run, persist the next state. Driven entirely
with fakes — a fake clock (now is passed in), a fake in-memory store, a fake
target, and a fake tracker. No real DB, no real agent, no LLM.
"""
from datetime import datetime, timedelta, timezone

from chronos.models import Job, ACTIVE, PAUSED, DONE
from chronos.registry import TargetRegistry
from chronos.ticker import tick, due_jobs


GRACE = timedelta(seconds=300)


def _utc(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


# --- a fake store: holds Jobs in memory, mutates them in place ---

class FakeStore:
    def __init__(self, jobs):
        self.jobs = jobs

    def fetch_due(self, now):
        return due_jobs(self.jobs, now)

    def apply(self, job, decision, now, fired):
        job.status = decision.new_status
        job.next_run_at = decision.new_next_run_at
        job.run_count = decision.new_run_count
        if fired:
            job.last_run_at = now


# --- a fake tracker mimicking the metis `track(...)` context manager ---

class _Run:
    def __init__(self):
        self.metrics = {}
        self.output = None
        self.error = None

    def set_metrics(self, **kw):
        self.metrics.update(kw)

    def set_output(self, o):
        self.output = o

    def fail(self, e):
        self.error = e


class FakeTracker:
    def __init__(self):
        self.runs = []

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        self._run = _Run()
        return self

    def __enter__(self):
        self.runs.append((self.kwargs, self._run))
        return self._run

    def __exit__(self, *exc):
        return False


def _counting_target():
    calls = []

    def target(params):
        calls.append(params)
        return {"ok": True, "detail": "fired"}

    return target, calls


def _registry_with(name, fn):
    reg = TargetRegistry()
    reg.register(name, fn)
    return reg


# --- due_jobs: only due AND active ---

def test_due_jobs_returns_only_active_jobs_that_are_due():
    now = _utc(2026, 6, 16, 7)
    due = Job(kind="one_shot", schedule="x", target_name="t", next_run_at=_utc(2026, 6, 16, 6), id="due")
    future = Job(kind="one_shot", schedule="x", target_name="t", next_run_at=_utc(2026, 6, 16, 8), id="future")
    paused = Job(kind="one_shot", schedule="x", target_name="t", next_run_at=_utc(2026, 6, 16, 6), status=PAUSED, id="paused")
    done = Job(kind="one_shot", schedule="x", target_name="t", next_run_at=_utc(2026, 6, 16, 6), status=DONE, id="done")

    result = [j.id for j in due_jobs([due, future, paused, done], now)]
    assert result == ["due"]


def test_due_jobs_sorted_by_next_run_at():
    now = _utc(2026, 6, 16, 9)
    a = Job(kind="one_shot", schedule="x", target_name="t", next_run_at=_utc(2026, 6, 16, 8), id="a")
    b = Job(kind="one_shot", schedule="x", target_name="t", next_run_at=_utc(2026, 6, 16, 7), id="b")
    assert [j.id for j in due_jobs([a, b], now)] == ["b", "a"]


# --- one_shot fires exactly once, then done ---

def test_one_shot_fires_once_then_done_and_never_again():
    target, calls = _counting_target()
    job = Job(kind="one_shot", schedule="x", target_name="ping", params={"n": 1},
              next_run_at=_utc(2026, 6, 16, 7), id="j1")
    store = FakeStore([job])
    reg = _registry_with("ping", target)
    tracker = FakeTracker()

    tick(store, reg, tracker, now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert calls == [{"n": 1}]
    assert job.status == DONE
    assert job.last_run_at == _utc(2026, 6, 16, 7)

    # A later tick must not fire it again.
    tick(store, reg, tracker, now=_utc(2026, 6, 16, 8), grace=GRACE)
    assert calls == [{"n": 1}]


# --- recurring fires and advances to the next slot ---

def test_recurring_fires_and_reschedules():
    target, calls = _counting_target()
    job = Job(kind="recurring", schedule="0 9 * * *", target_name="ping",
              next_run_at=_utc(2026, 6, 16, 7), id="r1")  # 09:00 Berlin = 07:00 UTC
    store = FakeStore([job])
    reg = _registry_with("ping", target)

    tick(store, reg, FakeTracker(), now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert len(calls) == 1
    assert job.status == ACTIVE
    assert job.next_run_at == _utc(2026, 6, 17, 7)


# --- misfire: one_shot beyond grace is missed (no fire) ---

def test_one_shot_missed_beyond_grace_does_not_fire():
    target, calls = _counting_target()
    job = Job(kind="one_shot", schedule="x", target_name="ping",
              next_run_at=_utc(2026, 6, 16, 7), id="m1")
    store = FakeStore([job])
    events = tick(store, _registry_with("ping", target),
                  FakeTracker(), now=_utc(2026, 6, 16, 7) + timedelta(seconds=600), grace=GRACE)
    assert calls == []
    assert job.status == DONE
    assert events[0]["fired"] is False
    assert events[0]["note"] == "missed"


# --- misfire: recurring missed coalesces (no fire), jumps forward ---

def test_recurring_missed_coalesces_without_firing():
    target, calls = _counting_target()
    job = Job(kind="recurring", schedule="0 9 * * *", target_name="ping",
              next_run_at=_utc(2026, 6, 10, 7), id="r2")
    store = FakeStore([job])
    tick(store, _registry_with("ping", target),
         FakeTracker(), now=_utc(2026, 6, 16, 6), grace=GRACE)
    assert calls == []
    assert job.status == ACTIVE
    assert job.next_run_at == _utc(2026, 6, 16, 7)  # today's upcoming slot


# --- paused jobs never fire ---

def test_paused_job_does_not_fire():
    target, calls = _counting_target()
    job = Job(kind="recurring", schedule="0 9 * * *", target_name="ping",
              next_run_at=_utc(2026, 6, 16, 7), status=PAUSED, id="p1")
    store = FakeStore([job])
    tick(store, _registry_with("ping", target), FakeTracker(),
         now=_utc(2026, 6, 16, 7), grace=GRACE)
    assert calls == []
    assert job.status == PAUSED


# --- every fire is logged as a chronos Metis run ---

def test_fire_is_logged_as_chronos_metis_run():
    target, _ = _counting_target()
    job = Job(kind="recurring", schedule="0 9 * * *", target_name="ping",
              next_run_at=_utc(2026, 6, 16, 7), id="r3")
    tracker = FakeTracker()
    tick(FakeStore([job]), _registry_with("ping", target), tracker,
         now=_utc(2026, 6, 16, 7), grace=GRACE)

    assert len(tracker.runs) == 1
    kwargs, run = tracker.runs[0]
    assert kwargs["agent"] == "chronos"
    assert run.metrics["job_id"] == "r3"
    assert run.metrics["target"] == "ping"
    assert run.metrics["kind"] == "recurring"
    assert run.metrics["trigger_ok"] is True


def test_recurring_with_max_runs_fires_three_times_then_pauses():
    # The headline demo: every-15s job, max_runs=3 -> 3 fires, 3 chronos runs,
    # then it pauses itself and never fires again.
    target, calls = _counting_target()
    job = Job(kind="recurring", schedule="* * * * * */15", target_name="ping",
              next_run_at=_utc(2026, 6, 16, 7, 0), id="lim", max_runs=3, run_count=0)
    store = FakeStore([job])
    reg = _registry_with("ping", target)
    tracker = FakeTracker()

    # Three successive due ticks, 15s apart.
    base = _utc(2026, 6, 16, 7, 0)
    for i in range(5):  # extra ticks prove it stays paused
        now = base + timedelta(seconds=15 * i)
        # keep it "due" each cycle as the daemon would (next_run_at advanced by apply)
        tick(store, reg, tracker, now=max(now, job.next_run_at or now), grace=GRACE)

    assert len(calls) == 3
    assert len(tracker.runs) == 3
    assert job.status == PAUSED
    assert job.run_count == 3
    # all three runs carry the same job_id, in order
    job_ids = [run.metrics["job_id"] for _, run in tracker.runs]
    assert job_ids == ["lim", "lim", "lim"]


def test_missed_run_is_not_logged_as_a_fire():
    # Only fires are Metis runs; a missed/coalesced slot is not a fire.
    target, _ = _counting_target()
    job = Job(kind="one_shot", schedule="x", target_name="ping",
              next_run_at=_utc(2026, 6, 16, 7), id="m2")
    tracker = FakeTracker()
    tick(FakeStore([job]), _registry_with("ping", target), tracker,
         now=_utc(2026, 6, 16, 7) + timedelta(seconds=600), grace=GRACE)
    assert tracker.runs == []
