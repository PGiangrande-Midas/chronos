-- Chronos: the persistent job-store. Run once in the Supabase SQL editor
-- (same shared Pantheon instance as Mnemosyne / Metis).
--
-- Persistence is the whole point: the plan lives in this table, not in RAM, so
-- Chronos survives restarts. Every timestamp is UTC; recurring cron expressions
-- are interpreted in Europe/Berlin by the daemon (see chronos/schedule.py).
create table if not exists chronos_jobs (
  id            uuid primary key default gen_random_uuid(),
  name          text,
  kind          text not null check (kind in ('one_shot','recurring')),
  schedule      text not null,          -- one_shot: ISO-8601 UTC timestamp; recurring: cron expr
  target_name   text not null,          -- key into the injected TargetRegistry
  params        jsonb not null default '{}'::jsonb,
  status        text not null default 'active' check (status in ('active','paused','done')),
  catch_up_once boolean not null default false,   -- recurring: fire once even if a slot was missed
  next_run_at   timestamptz,            -- ALWAYS UTC
  last_run_at   timestamptz,
  created_at    timestamptz not null default now()
);

-- The ticker's hot query: "active jobs whose time has come".
create index if not exists chronos_jobs_due_idx on chronos_jobs (status, next_run_at);

-- Private dev: disable RLS so the anon/service key can read and write (same as
-- Mnemosyne / Metis).
alter table chronos_jobs disable row level security;
