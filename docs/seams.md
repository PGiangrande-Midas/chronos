# Seams

Deliberate edges where Chronos v1 stops. Each is a clean cut, not a missing piece —
the architecture leaves room for it without rework. v1 is one process, one table,
one-shot + recurring + pause/resume. That is enough to be the first daemon.

## 1. At-least-once vs at-most-once firing (delivery semantics)

The subtle one. A tick does three things per job: **fire the target**, then **persist
the new state** (`status` / `next_run_at` / `last_run_at`). These are not atomic. If the
process crashes *between* them:

- crash **after fire, before persist** → on restart the job still looks due → it fires
  **again** (at-least-once / possible duplicate).
- a naive reordering (persist first, then fire) would instead risk **never** firing on a
  crash in the gap (at-most-once / possible drop).

Chronos v1 chooses fire-then-persist and is **single-process**, so the window is tiny and
there is exactly one ticker — duplicates are rare and never concurrent. We do **not** yet
guarantee exactly-once. The proper fix is **idempotency**: a `fired` ledger keyed by
`(job_id, scheduled_slot)` written transactionally, so a replayed fire is recognised and
skipped; or an advisory lock / `SELECT ... FOR UPDATE SKIP LOCKED` claim so multiple
daemons can't double-fire. Out of scope for v1; the `chronos_jobs` row already carries
enough (`next_run_at`, `last_run_at`) to add a slot ledger later without migration pain.

## 2. Retry of failed triggers

A failed trigger (target raised, HTTP non-2xx, unknown target) is **logged** — captured in
the fire's Metis run as `trigger_ok=false` with `success=false` — and then dropped. v1 does
**not** retry. Rationale: a *recurring* job simply fires again next cycle, and a one-shot
failure is visible in Metis. A real retry policy (backoff, max attempts, dead-letter)
belongs here later; Atlas already proves a per-task retry shape that could be borrowed.

## 3. Job priorities

All due jobs in a tick are treated equally (fired in `next_run_at` order). No priority
lanes, no preemption, no weighting. If two jobs are due at once, both fire; order is purely
chronological. A `priority` column + ordering/QoS is a later seam.

## 4. NL scheduling via Hermes

Chronos parses **no** natural language and decides **nothing** about what to do. It takes
structured jobs (when + what) and fires them. Turning *"remind me Tuesday at 9"* into a
`chronos_jobs` row (cron `0 9 * * 2`, target, params) is **Hermes'** job — Hermes owns
intent + NL, Chronos owns time + mechanics. The seam is the job-store itself: Hermes (or any
agent) writes a row, Chronos fires it. Keeping this split is what keeps Chronos thin.

## 5. Run-limit as first-class columns

A recurring job can auto-pause after `max_runs` fires (`--max-runs N`). The limit and the
running count are persisted **schema-free**, under a reserved `_chronos` key inside the
`params` jsonb, so the feature shipped without a migration; the db layer maps it to/from
clean `Job.max_runs` / `Job.run_count` fields and strips it before the target sees
`params`. The clean version is two real columns (`max_runs int`, `run_count int`) — better
for indexing/queries ("show jobs near their limit") and avoids overloading the target
payload column. Deferred to keep v1 migration-free.

Related latency note: each fire opens a Metis `track()`, whose validator makes a synchronous
Haiku verdict call in `__exit__`. That blocks the single ticker loop ~2–3s per fire (the
fire itself is instant), so observed inter-fire wall-clock gaps drift a few seconds off the
nominal cadence. The *schedule* is unaffected (it's an absolute grid); only the daemon's
reaction time drifts. Making the Metis log fire-and-forget / async is a later seam. The
verdict's cost lands on Metis, never on the chronos run (`cost_cents` stays null).

## 6. Distributed / HA scheduling

One process, one loop. No leader election, no sharding, no clustering. For a single laptop
daemon this is correct. Horizontal scale would need the claim/lock from seam #1 plus a
coordinator — explicitly not built.
