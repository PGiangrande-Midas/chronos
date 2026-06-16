"""Chronos viewer — Port 8600.

Deliberately simpler than the Atlas viewer: no DAG, no live stream. Two reads off
the shared Supabase, polled by the page:
  - the SCHEDULE: active/paused/done jobs and their next_run_at (from chronos_jobs)
  - the FIRE LOG: recent chronos fires (from Metis runs where agent_name='chronos')

    python -m uvicorn viewer.server:app --port 8600
"""
from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from chronos.db import JobStore
from metis.db import fetch_runs

app = FastAPI(title="Chronos Viewer")
_HTML = Path(__file__).parent / "index.html"


def _iso(dt):
    return dt.isoformat() if dt else None


@app.get("/")
def index():
    return HTMLResponse(_HTML.read_text(encoding="utf-8"))


@app.get("/api/schedule")
def api_schedule():
    jobs = JobStore().list_jobs()
    return {
        "jobs": [
            {
                "id": j.id, "name": j.name, "kind": j.kind, "status": j.status,
                "schedule": j.schedule, "target": j.target_name,
                "run_count": j.run_count, "max_runs": j.max_runs,
                "next_run_at": _iso(j.next_run_at), "last_run_at": _iso(j.last_run_at),
            }
            for j in jobs
        ]
    }


@app.get("/api/fires")
def api_fires(limit: int = 50):
    runs = fetch_runs(limit=limit, agent_name="chronos")
    out = []
    for r in runs:
        m = r.get("agent_metrics") or {}
        out.append({
            "timestamp": r.get("timestamp"),
            "target": m.get("target"),
            "kind": m.get("kind"),
            "job_id": m.get("job_id"),
            "trigger_ok": m.get("trigger_ok"),
            "success": r.get("success"),
            "cost_cents": r.get("cost_cents"),
        })
    return {"fires": out}
