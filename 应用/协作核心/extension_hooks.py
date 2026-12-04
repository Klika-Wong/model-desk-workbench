"""Reserved extension hook registry for future workbench optimizations.

Provides thread-safe, zero-overhead extension points without altering core
deterministic dispatch, ledger, or stage-controller invariants:
- Route scorers (`score_candidates`): reserved for A/B, quota-aware, or 7B routing.
- Lifecycle event hooks (`emit_event`): reserved for auto-wakeup, notifications, telemetry.
- Context strategies (`apply_context_strategy`): reserved for adaptive context pruning.
"""
from __future__ import annotations

from threading import RLock
from typing import Any, Callable


class ExtensionHookError(ValueError):
    """Raised when an invalid hook registration or unknown strategy is requested."""


_LOCK = RLock()
_ROUTE_SCORERS: dict[str, Callable[[list[dict], dict], list[dict]]] = {}
_EVENT_HOOKS: dict[str, list[tuple[str, Callable[[dict], Any]]]] = {}
_CONTEXT_STRATEGIES: dict[str, Callable[..., dict]] = {}

VALID_EVENTS = frozenset({
    "before_dispatch",
    "after_dispatch",
    "on_failover",
    "on_stage_accept",
    "on_stage_recover",
})


def register_route_scorer(name: str, scorer: Callable[[list[dict], dict], list[dict]]) -> None:
    if not isinstance(name, str) or not name.strip() or not callable(scorer):
        raise ExtensionHookError("scorer name and callable required")
    with _LOCK:
        _ROUTE_SCORERS[name.strip()] = scorer


def score_candidates(candidates: list[dict], context: dict | None = None, *, scorer_name: str | None = None) -> list[dict]:
    """Return candidates ordered by a registered scorer, or unchanged if none registered."""
    ctx = dict(context or {})
    with _LOCK:
        if scorer_name is not None:
            fn = _ROUTE_SCORERS.get(scorer_name)
            if fn is None:
                raise ExtensionHookError(f"unknown route scorer: {scorer_name}")
            return list(fn(list(candidates), ctx))
        if not _ROUTE_SCORERS:
            return list(candidates)
        fn = next(iter(_ROUTE_SCORERS.values()))
    return list(fn(list(candidates), ctx))


def register_event_hook(event_name: str, hook_id: str, callback: Callable[[dict], Any]) -> None:
    if event_name not in VALID_EVENTS:
        raise ExtensionHookError(f"unsupported lifecycle event: {event_name}")
    if not isinstance(hook_id, str) or not hook_id.strip() or not callable(callback):
        raise ExtensionHookError("hook_id and callable required")
    with _LOCK:
        hooks = _EVENT_HOOKS.setdefault(event_name, [])
        hooks[:] = [(hid, cb) for hid, cb in hooks if hid != hook_id.strip()]
        hooks.append((hook_id.strip(), callback))


def emit_event(event_name: str, payload: dict | None = None) -> list[dict]:
    """Invoke registered hooks for `event_name`, isolating any hook exceptions."""
    if event_name not in VALID_EVENTS:
        raise ExtensionHookError(f"unsupported lifecycle event: {event_name}")
    data = dict(payload or {})
    with _LOCK:
        hooks = list(_EVENT_HOOKS.get(event_name, []))
    results: list[dict] = []
    for hook_id, cb in hooks:
        try:
            res = cb(data)
            results.append({"hook_id": hook_id, "ok": True, "result": res})
        except Exception as exc:
            results.append({"hook_id": hook_id, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return results


def register_context_strategy(name: str, strategy: Callable[..., dict]) -> None:
    if not isinstance(name, str) or not name.strip() or not callable(strategy):
        raise ExtensionHookError("strategy name and callable required")
    with _LOCK:
        _CONTEXT_STRATEGIES[name.strip()] = strategy


def apply_context_strategy(name: str, archive: Any, **kwargs) -> dict:
    with _LOCK:
        fn = _CONTEXT_STRATEGIES.get(name)
    if fn is None:
        raise ExtensionHookError(f"unknown context strategy: {name}")
    return fn(archive, **kwargs)


def list_extensions() -> dict:
    with _LOCK:
        return {
            "route_scorers": sorted(_ROUTE_SCORERS),
            "event_hooks": {ev: [hid for hid, _ in hooks] for ev, hooks in _EVENT_HOOKS.items() if hooks},
            "context_strategies": sorted(_CONTEXT_STRATEGIES),
        }


def clear_extensions() -> None:
    with _LOCK:
        _ROUTE_SCORERS.clear()
        _EVENT_HOOKS.clear()
        _CONTEXT_STRATEGIES.clear()
