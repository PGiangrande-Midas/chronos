# Chronos — Pantheon Tag 9 (Scheduling)

The time-brain, and the **first daemon**. Chronos is a persistent job-store plus a
ticker that fires *other* agents/workflows at the right time. It is pure mechanics:
**no LLM calls, no synthesis step, no cost** — it parses no language and decides
nothing. It takes structured jobs (*when* + *what*) and fires them on time.

> Turning "remind me Tuesday" into a job is **Hermes'** work (intent + NL). Chronos
> owns only *time + mechanics*. That split is what keeps it thin.

## Architecture

```
chronos/
  models.py    Job dataclass (round-trips with the chronos_jobs row)
  schedule.py  PURE: next_run (cron in Europe/Berlin -> UTC) + plan_tick (misfire policy)
  registry.py  TargetRegistry: name -> callable, injected at startup (never imports an agent)
  ticker.py    due_jobs + tick(): fetch due, decide, fire, log to Metis, persist
  db.py        JobStore: the persistent store on the shared Pantheon Supabase
  targets.py   real target wiring (telegram_ping via Hermes' bot) + build_registry()
  daemon.py    the loop: `python -m chronos.daemon`
  cli.py       add / list / pause / resume jobs
viewer/        port 8600: schedule table + fire log
```

**Dependency direction (clean):** `chronos -> metis` (track), `chronos -> injected
target callables`. No agent imports chronos. Editable installs, like the rest of the
family.

### Persistence is the whole point

The plan lives in Supabase, not in RAM. Every tick re-reads `chronos_jobs`, so the
daemon can be killed and restarted and lose nothing — the jobs are still there and
keep firing. (Proven below.)

### Timezone

Paul is in Berlin. Cron expressions are interpreted in **Europe/Berlin**; every
timestamp is stored in **UTC**. So a `0 9 * * *` job fires at 09:00 Berlin in both
summer (07:00 UTC) and winter (08:00 UTC).

### Misfire / catch-up policy

What happens to a job that came due while Chronos was off (laptop asleep, process
restarting)?

- **one_shot** — fire **once** if no later than the grace window (`CHRONOS_GRACE_SECONDS`,
  default 300s; "late is better than never"), otherwise log **missed** and skip. Either
  way → `done`.
- **recurring** — **never replay the backlog** (no thundering herd). A normal on-time
  tick (within grace) fires once; a slot missed beyond grace does **not** fire — both
  cases **coalesce** to the next future slot. Optional `--catch-up` fires exactly once.

### Run limit (auto-pause)

A recurring job may carry `--max-runs N`: it fires N times (only *actual* fires count —
coalesced misses don't) and then sets **itself** to `paused`. The counter is persisted, so
it survives restarts. Storage is schema-free: it lives under a reserved `_chronos` key in
the `params` jsonb and is stripped before the target sees `params` (promoting it to
first-class columns is a seam).

`POLL_INTERVAL` (30s) ≪ `GRACE` (300s), so a normal tick is always inside the grace
window and never mistaken for a misfire.

### Metis from the start

Every fire is logged as a Metis run (`agent="chronos"`, metrics: `job_id`, `target`,
`kind`, `fired_at`, `trigger_ok`). Chronos makes no LLM calls → **`cost_cents` is null,
which is expected**, not a nesting bug. If a fired target (e.g. Atlas) opens its own
`track()`, that is nested tracking — already proven clean.

## Setup

1. **Create the table.** Run [`schema.sql`](schema.sql) once in the Supabase SQL editor
   (same shared instance as Mnemosyne / Metis).
2. **Configure.** Copy `.env.example` → `.env` and fill in `SUPABASE_URL` / `SUPABASE_KEY`,
   `TELEGRAM_BOT_TOKEN`, `CHRONOS_TELEGRAM_CHAT_ID`.
3. **Install.** `pip install -e .`

## Use

```bash
# Add a one-shot that pings Telegram in 90 seconds:
python -m chronos.cli add --kind one_shot --target telegram_ping --in 90 \
    --name "demo" --param text="Hello from Chronos"

# Add a recurring job (cron interpreted in Europe/Berlin):
python -m chronos.cli add --kind recurring --target telegram_ping \
    --cron "0 9 * * *" --param text="good morning"

# Recurring with second-resolution + auto-pause after 3 fires (the demo):
python -m chronos.cli add --kind recurring --target noop \
    --cron "* * * * * */15" --max-runs 3 --name demo-15s --param text="15s tick"

python -m chronos.cli list
python -m chronos.cli pause  <job_id>
python -m chronos.cli resume <job_id>

# Run the ticker (the first daemon):
python -m chronos.daemon

# Viewer (schedule + fire log):
python -m uvicorn viewer.server:app --port 8600
```

## Tests

The heart (job-store + ticker + misfire) is TDD'd with fakes — fake clock, fake target,
in-memory store, no real DB or agent:

```bash
python -m pytest -q     # 23 passed
```

Covers: one_shot fires exactly once then done; recurring computes the next `next_run_at`
via croniter; the misfire policy (one_shot grace vs recurring coalesce); paused jobs don't
fire; the ticker only picks up due active jobs; DST-correct Berlin→UTC.

## Seams

See [`docs/seams.md`](docs/seams.md): at-least-once vs at-most-once delivery (process
crash mid-tick), retry of failed triggers, job priorities, NL-scheduling via Hermes,
distributed scheduling. All deliberately out of v1.
