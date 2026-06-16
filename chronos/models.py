"""The shape of a job. A row in chronos_jobs round-trips through this dataclass.

Chronos holds no logic about WHAT a job means — only when it runs (schedule),
what to fire (target_name + params) and its lifecycle (status). NL parsing
("remind me Tuesday") is Hermes' job; here everything is already structured.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

ONE_SHOT = "one_shot"
RECURRING = "recurring"

ACTIVE = "active"
PAUSED = "paused"
DONE = "done"


@dataclass
class Job:
    kind: str                       # ONE_SHOT | RECURRING
    schedule: str                   # one_shot: ISO-8601 timestamp; recurring: cron expr
    target_name: str                # key into the injected TargetRegistry
    params: dict = field(default_factory=dict)
    id: Optional[str] = None
    name: Optional[str] = None
    status: str = ACTIVE
    catch_up_once: bool = False     # recurring: fire once even if a slot was missed
    max_runs: Optional[int] = None  # recurring: auto-pause after this many fires (None = unlimited)
    run_count: int = 0              # recurring: fires so far (counts only actual fires)
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
