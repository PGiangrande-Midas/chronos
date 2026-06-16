"""The target registry — injected wiring, never imports.

Chronos does not import Hephaestus, Atlas, or Hermes. It holds a map of
target-name -> callable that the host (demo.py / daemon) wires at startup, exactly
the way Atlas takes its collaborators as injected callables. Tests register fakes;
the demo registers a real target (a Hermes/Telegram message).

A target callable has the signature:

    Callable[[dict], dict]      # params in, {"ok": bool, "detail": str} out

A failed or unknown target is turned into an error result and logged — it never
crashes the ticker. v1 has no retry of failed triggers (a recurring job runs again
next cycle anyway); see docs/seams.md.
"""
from __future__ import annotations

from typing import Callable

TargetCallable = Callable[[dict], dict]


class TargetRegistry:
    def __init__(self) -> None:
        self._targets: dict[str, TargetCallable] = {}

    def register(self, name: str, fn: TargetCallable) -> None:
        self._targets[name] = fn

    def names(self) -> list[str]:
        return sorted(self._targets)

    def fire(self, name: str, params: dict) -> dict:
        fn = self._targets.get(name)
        if fn is None:
            return {"ok": False, "detail": f"unknown target: {name}"}
        try:
            return fn(params or {})
        except Exception as exc:  # a failed trigger is data, not a crash
            return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
