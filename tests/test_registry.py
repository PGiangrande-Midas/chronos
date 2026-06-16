"""The target registry: a map target-name -> callable, wired at startup (injected,
exactly like Atlas injects its collaborators). Chronos imports no agent; it only
holds callables someone else registered.
"""
from chronos.registry import TargetRegistry


def test_fire_calls_the_registered_callable_with_params():
    seen = {}

    def fake_target(params: dict) -> dict:
        seen.update(params)
        return {"ok": True, "detail": "done"}

    reg = TargetRegistry()
    reg.register("ping", fake_target)

    result = reg.fire("ping", {"text": "hello"})

    assert result == {"ok": True, "detail": "done"}
    assert seen == {"text": "hello"}


def test_fire_unknown_target_returns_error_without_raising():
    reg = TargetRegistry()
    result = reg.fire("nope", {})
    assert result["ok"] is False
    assert "nope" in result["detail"]


def test_fire_swallows_target_exception_into_error_result():
    # A failed trigger is logged, never crashes the ticker (v1: no retry).
    def boom(params: dict) -> dict:
        raise RuntimeError("kaboom")

    reg = TargetRegistry()
    reg.register("boom", boom)

    result = reg.fire("boom", {})
    assert result["ok"] is False
    assert "kaboom" in result["detail"]
