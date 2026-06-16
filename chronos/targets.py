"""Real target wiring — the injected callables the daemon/demo hand to Chronos.

This is the seam where Chronos meets the rest of the Pantheon. Chronos core imports
none of it; the host builds a registry here and injects it. The first real target is
a Hermes/Telegram message: it sends through the same bot token Hermes uses, to Paul's
chat. Free, no LLM, and a visible side-effect (a push on Paul's phone) that proves
cross-repo firing.

A target callable is `Callable[[dict], dict]` -> {"ok": bool, "detail": str}.
"""
from __future__ import annotations

import json
import os
import urllib.request

from .registry import TargetRegistry


def telegram_ping(params: dict) -> dict:
    """Send a Telegram message via Hermes' bot. params: {text, chat_id?}."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = params.get("chat_id") or os.environ.get("CHRONOS_TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return {"ok": False, "detail": "missing TELEGRAM_BOT_TOKEN or chat_id"}
    text = params.get("text", "Chronos ping")
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload, headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = 200 <= resp.status < 300
            return {"ok": ok, "detail": f"telegram HTTP {resp.status}"}
    except Exception as exc:
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def noop(params: dict) -> dict:
    """A side-effect-free target. Still a real fire: it goes through the registry and
    is logged as a chronos Metis run. Handy for demos/tests where you want the run
    record without pinging anyone."""
    return {"ok": True, "detail": params.get("text", "noop")}


def build_registry() -> TargetRegistry:
    """Wire the real targets. Add more here as the Pantheon grows (e.g. an
    atlas_workflow target wrapping asyncio.run(orchestrate(...)))."""
    reg = TargetRegistry()
    reg.register("telegram_ping", telegram_ping)
    reg.register("noop", noop)
    return reg
