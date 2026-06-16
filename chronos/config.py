import os

from dotenv import load_dotenv

load_dotenv()

# Cron expressions are interpreted in Paul's wall-clock zone; timestamps are stored
# in UTC. This split is the whole point of timezone correctness — see schedule.py.
TIMEZONE = "Europe/Berlin"

# Ticker cadence. The daemon wakes every POLL_INTERVAL seconds, fetches due jobs,
# fires them. POLL_INTERVAL must stay well below GRACE so a normal on-time tick is
# always inside the grace window (and so is never mistaken for a misfire).
POLL_INTERVAL_SECONDS = int(os.environ.get("CHRONOS_POLL_INTERVAL", "30"))

# Misfire grace window. A job that came due while Chronos was down still fires if it
# is no later than GRACE; beyond that it is a misfire (see schedule.plan_tick).
GRACE_SECONDS = int(os.environ.get("CHRONOS_GRACE_SECONDS", "300"))

JOBS_TABLE = "chronos_jobs"


def supabase_url() -> str:
    return os.environ["SUPABASE_URL"]


def supabase_key() -> str:
    return os.environ["SUPABASE_KEY"]
