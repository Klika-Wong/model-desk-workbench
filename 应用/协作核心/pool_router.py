"""Quota-aware routing inside the user's already authorized model pool.

The behaviour is borrowed from Magpie in one narrow sense: when one
subscription truly runs out of quota, the next authorized candidate may take
over. Everything else stays deliberately conservative:

* Every candidate (including the first one) is re-checked by
  :func:`dispatch_policy.evaluate_dispatch`; a disabled card, an unknown model,
  a closed workflow or ``paid_allowed=False`` is honoured on every attempt.
* Quota exhaustion is recognised from explicit provider messages, never from a
  bare HTTP status code. ``429`` means a temporary rate limit, not "no quota".
* Authentication failures stop immediately: blind retries across accounts are
  how credential loops start.
* A prompt that was already sent and then timed out / lost its stream has an
  unknown result. It is never replayed automatically and the caller receives
  ``needs_manual_recovery=True``.
* Attempts are bounded (``max_attempts``) and every attempt is recorded with
  host, model, opaque account reference, outcome, failure kind and reason.

The result shape is the fixed contract consumed by the W3 audit panel::

    {
        "logical_call_id": str,
        "requested_config": {"host", "model", "effort", "account_ref",
                             "allow_failover"},
        "applied_config": {"host", "model", "effort", "account_ref"},
        "failover_attempts": [
            {"attempt", "entry_id", "host", "model", "account_ref",
             "outcome", "failure_kind", "reason"}, ...
        ],
        ...
    }

No credential is read, stored or returned by this module.
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import uuid

from dispatch_policy import evaluate_dispatch
from model_pool import ModelPoolStore

__all__ = [
    "AUTH_FAILED",
    "DISPATCH_BLOCKED",
    "OTHER_FAILURE",
    "QUOTA_EXHAUSTED",
    "RATE_LIMITED",
    "TIMEOUT_OR_UNKNOWN",
    "classify_failure",
    "route_with_failover",
]

QUOTA_EXHAUSTED = "quota_exhausted"
AUTH_FAILED = "auth_failed"
RATE_LIMITED = "rate_limited"
TIMEOUT_OR_UNKNOWN = "timeout_or_unknown"
OTHER_FAILURE = "failed"
DISPATCH_BLOCKED = "dispatch_gate"

# Explicit natural-language signals. Casefolded substring matching only; the
# lists are intentionally narrow so an unrelated error is never called quota.
_QUOTA_SIGNALS = (
    "hit your usage limit",
    "usage limit reached",
    "insufficient_quota",
    "insufficient quota",
    "quota exceeded",
    "quota_exhausted",
    "credit balance is too low",
    "out of credits",
    "exceeded your current quota",
    "额度已用尽",
    "额度耗尽",
    "余额不足",
    "配额已用完",
)
_AUTH_SIGNALS = (
    "authentication required",
    "authentication failed",
    "auth failed",
    "not logged in",
    "not authenticated",
    "invalid api key",
    "unauthorized",
    "未登录",
    "认证失败",
    "请先登录",
)
_RATE_LIMIT_SIGNALS = (
    "rate limit",
    "rate_limit",
    "too many requests",
    "temporarily rate limited",
    "限流",
    "请求过于频繁",
)
_TIMEOUT_SIGNALS = (
    "timed out",
    "timeout",
    "超时",
    "broken pipe",
    "connection reset",
    "connection aborted",
    "sse 未返回",
    "stream closed",
    "result unknown",
    "outcome unknown",
    "断流",
    "连接中断",
)


def _as_status(value) -> int | None:
    if type(value) is bool:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def classify_failure(result: dict | None = None, *, error: str | None = None,
                     http_status=None) -> tuple[str, str]:
    """Return ``(failure_kind, reason)`` for one failed runner result.

    Text signals take precedence over status codes on purpose. A bare ``429``
    is a rate limit; only an explicit quota message is treated as exhausted.
    """
    result = result if isinstance(result, dict) else {}
    text = error if error is not None else result.get("error")
    text = str(text or "")
    lowered = text.casefold()
    status = _as_status(http_status if http_status is not None else
                        result.get("http_status", result.get("status_code")))

    if any(result.get(k) for k in ("side_effects", "side_effect_possible", "cancelled", "interrupted")):
        return TIMEOUT_OR_UNKNOWN, "可能有副作用或执行中断，禁止自动重放"
    if result.get("result_unknown") is True or result.get("outcome_unknown") is True:
        return TIMEOUT_OR_UNKNOWN, "运行结果未知，禁止自动重放"
    if result.get("prompt_sent") is True and result.get("ok") is not True:
        return TIMEOUT_OR_UNKNOWN, "prompt 已发送但结果未知，禁止自动重放"
    for token in _TIMEOUT_SIGNALS:
        if token in lowered:
            return TIMEOUT_OR_UNKNOWN, f"超时/断流：{text.strip() or token}"
    for token in _AUTH_SIGNALS:
        if token in lowered:
            return AUTH_FAILED, f"认证失败，停止转移：{text.strip() or token}"
    for token in _QUOTA_SIGNALS:
        if token in lowered:
            return QUOTA_EXHAUSTED, f"明确命中额度耗尽信号：{text.strip()}"
    if status == 429 or any(token in lowered for token in _RATE_LIMIT_SIGNALS):
        return RATE_LIMITED, f"临时限流（HTTP {status if status else 'unknown'}），不按额度转移"
    if status in (401, 403):
        return AUTH_FAILED, f"认证失败（HTTP {status}），停止转移"
    return OTHER_FAILURE, text.strip() or f"执行失败（HTTP {status if status else 'unknown'}）"


def _selection(host, model, effort, account_ref) -> dict:
    return {
        "host": str(host or "").strip(),
        "model": str(model or "").strip(),
        "effort": str(effort or "medium").strip(),
        "account_ref": None if account_ref is None else str(account_ref),
    }


def _normalize_applied(value, fallback: dict) -> dict:
    value = value if isinstance(value, dict) else {}
    return {
        "host": str(value.get("host") or fallback["host"]),
        "model": str(value.get("model") or fallback["model"]),
        "effort": str(value.get("effort") or fallback["effort"]),
        "account_ref": (value.get("account_ref") if value.get("account_ref") is not None
                        else fallback["account_ref"]),
    }


def _candidate_key(selection: dict) -> tuple[str, str, str]:
    return (
        selection["host"].casefold(),
        selection["model"],
        "" if selection["account_ref"] is None else str(selection["account_ref"]),
    )


def _entry_selection(entry: dict, effort: str) -> dict:
    return _selection(entry.get("host"), entry.get("native_model"), effort,
                      entry.get("account_ref"))


def _matching_entry_id(entries: list[dict], selection: dict, skipped: set[str]) -> str | None:
    key = _candidate_key(selection)
    for entry in entries:
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or entry_id in skipped:
            continue
        candidate = _entry_selection(entry, selection["effort"])
        if selection["account_ref"] is None:
            # No account was pinned by the caller; mirror the dispatch gate's
            # wildcard rule and attribute the attempt to the top candidate.
            if (candidate["host"].casefold(), candidate["model"]) == key[:2]:
                return entry_id
        elif _candidate_key(candidate) == key:
            return entry_id
    return None


def _next_candidate(entries: list[dict], tried: set[tuple], depleted: set[str],
                    effort: str) -> dict | None:
    for entry in entries:
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or entry_id in depleted:
            continue
        if entry.get("quota_status") == "exhausted":
            continue
        candidate = _entry_selection(entry, effort)
        if not candidate["host"] or not candidate["model"]:
            continue
        if _candidate_key(candidate) in tried:
            continue
        return candidate
    return None


def _attempt(number: int, entry_id: str | None, selection: dict, outcome: str,
             failure_kind: str | None, reason: str) -> dict:
    return {
        "attempt": number,
        "entry_id": entry_id,
        "host": selection["host"],
        "model": selection["model"],
        "account_ref": selection["account_ref"],
        "outcome": outcome,
        "failure_kind": failure_kind,
        "reason": str(reason)[:1000],
    }


def _mark_exhausted(store, entry_id: str | None) -> bool:
    """Best-effort quota observation update; routing never fails because of it."""
    if store is None or not entry_id:
        return False
    try:
        store.upsert_entry({
            "id": entry_id,
            "quota_status": "exhausted",
            "quota_source": "runtime:quota_exhausted",
            "quota_updated_at": datetime.now(timezone.utc).isoformat(),
        })
        return True
    except Exception:
        return False


def _result(logical_call_id: str, requested: dict, applied: dict,
            attempts: list[dict], *, ok: bool, outcome: str,
            failure_kind: str | None, reason: str, output: str = "",
            runner_result: dict | None = None,
            needs_manual_recovery: bool = False) -> dict:
    return {
        "logical_call_id": logical_call_id,
        "requested_config": dict(requested),
        "applied_config": dict(applied),
        "failover_attempts": list(attempts),
        "ok": bool(ok),
        "outcome": outcome,
        "failure_kind": failure_kind,
        "reason": reason,
        "needs_manual_recovery": bool(needs_manual_recovery),
        "output": output,
        "runner_result": runner_result,
    }


def route_with_failover(project_root, *, host: str, model: str,
                        effort: str = "medium", account_ref: str | None = None,
                        allow_failover: bool = False, execute,
                        max_attempts: int = 3,
                        logical_call_id: str | None = None,
                        gate=None, pool=None, shadow=None) -> dict:
    """Run the existing gate and failover unchanged. Optionally audit the terminal choice."""
    result = _run_route(project_root, host=host, model=model, effort=effort, account_ref=account_ref,
                        allow_failover=allow_failover, execute=execute, max_attempts=max_attempts,
                        logical_call_id=logical_call_id, gate=gate, pool=pool)
    if shadow is not None:
        try:
            from shadow_router import audit
            audit(result, **shadow)
        except Exception:
            # An audit failure after dispatch must never prompt the caller to retry.
            logging.getLogger(__name__).warning("Shadow recommendation unavailable")
    return result


def _run_route(project_root, *, host, model, effort, account_ref, allow_failover, execute,
               max_attempts, logical_call_id, gate, pool):
    """Execute one logical call across authorized pool candidates.

    ``execute`` receives a selection dict ``{"host", "model", "effort",
    "account_ref", "entry_id"}`` and returns the existing runner result dict.
    It is called at most once per candidate. The caller keeps its own ledger;
    this function only classifies and records the failover chain.

    ``gate`` is injectable for offline tests but defaults to the real
    :func:`dispatch_policy.evaluate_dispatch`.
    """
    if not callable(execute):
        raise TypeError("execute must be callable")
    host = str(host or "").strip()
    model = str(model or "").strip()
    if not host or not model:
        raise ValueError("host and model are required")
    effort = str(effort or "medium").strip()
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("max_attempts must be a positive integer")
    if allow_failover:
        from policy_review import active
        try:
            allow_failover = bool(active(project_root).get("recovery", True))
        except Exception:
            allow_failover = False
    gate = gate or evaluate_dispatch
    logical_call_id = str(logical_call_id or uuid.uuid4().hex)

    requested = _selection(host, model, effort, account_ref)
    requested["allow_failover"] = bool(allow_failover)
    attempts: list[dict] = []
    tried: set[tuple] = set()
    depleted: set[str] = set()
    store = None
    entries: list[dict] = []
    try:
        store = pool if pool is not None else ModelPoolStore(project_root)
        entries = store.list_ordered_candidates()
    except Exception:
        # An unreadable pool is not permission to invent candidates.
        entries = []

    selection = dict(requested)
    selection.pop("allow_failover", None)
    applied = _normalize_applied(None, selection)
    last_result: dict | None = None

    while True:
        if len(attempts) >= max_attempts:
            return _result(
                logical_call_id, requested, applied, attempts,
                ok=False, outcome="max_attempts_stopped",
                failure_kind=attempts[-1]["failure_kind"] if attempts else None,
                reason=f"已达到最大尝试次数 {max_attempts}，停止转移",
                runner_result=last_result,
            )

        key = _candidate_key(selection)
        if key in tried:
            return _result(
                logical_call_id, requested, applied, attempts,
                ok=False, outcome="no_candidate", failure_kind=OTHER_FAILURE,
                reason="候选重复，停止转移以避免死循环",
                runner_result=last_result,
            )
        tried.add(key)
        is_initial = len(attempts) == 0
        entry_id = _matching_entry_id(entries, selection, depleted)

        decision = gate(
            project_root,
            host=selection["host"],
            model=selection["model"],
            effort=selection["effort"],
            account_ref=selection["account_ref"],
        )
        if not decision.get("allow"):
            reason = str(decision.get("reason") or "派发门禁拒绝")
            attempts.append(_attempt(len(attempts) + 1, entry_id, selection,
                                     "blocked", DISPATCH_BLOCKED, reason))
            if is_initial:
                return _result(
                    logical_call_id, requested, applied, attempts,
                    ok=False, outcome="blocked", failure_kind=DISPATCH_BLOCKED,
                    reason=reason,
                )
            # A later pool candidate rejected by the gate is skipped, never
            # forced through. Continue looking inside the authorized set.
            selection = _next_candidate(entries, tried, depleted, effort) or selection
            if _candidate_key(selection) in tried:
                return _result(
                    logical_call_id, requested, applied, attempts,
                    ok=False, outcome="no_candidate", failure_kind=DISPATCH_BLOCKED,
                    reason="没有其他通过门禁的已启用候选",
                )
            continue

        effective = (decision.get("effective_selection") or {}).get("applied")
        call_selection = dict(selection, entry_id=entry_id)
        try:
            runner_result = execute(call_selection)
        except Exception as exc:  # classification must still record the attempt
            runner_result = {
                "ok": False,
                "output": "",
                "error": f"{type(exc).__name__}: {exc}",
            }
        if not isinstance(runner_result, dict):
            runner_result = {
                "ok": False,
                "output": "",
                "error": "runner returned a non-dictionary result",
            }
        if runner_result.get("dispatch_blocked"):
            return _result(logical_call_id, requested, applied, attempts, ok=False,
                           outcome="dispatch_stopped", failure_kind=DISPATCH_BLOCKED,
                           reason=runner_result["error"], runner_result=last_result or runner_result,
                           needs_manual_recovery=True)
        last_result = runner_result
        applied = _normalize_applied(
            runner_result.get("applied_config") or effective, selection)

        if runner_result.get("ok") is True:
            attempts.append(_attempt(len(attempts) + 1, entry_id, selection,
                                     "completed", None, "执行成功"))
            return _result(
                logical_call_id, requested, applied, attempts,
                ok=True, outcome="completed", failure_kind=None,
                reason="执行成功",
                output=str(runner_result.get("output") or ""),
                runner_result=runner_result,
            )

        failure_kind, reason = classify_failure(runner_result)
        attempts.append(_attempt(len(attempts) + 1, entry_id, selection,
                                 failure_kind, failure_kind, reason))

        if failure_kind == QUOTA_EXHAUSTED:
            _mark_exhausted(store, entry_id)
            if entry_id:
                depleted.add(entry_id)
            if not allow_failover:
                return _result(
                    logical_call_id, requested, applied, attempts,
                    ok=False, outcome=QUOTA_EXHAUSTED,
                    failure_kind=QUOTA_EXHAUSTED,
                    reason="额度耗尽；用户未授权自动转移，已停止且未替换型号",
                    output=str(runner_result.get("output") or ""),
                    runner_result=runner_result,
                )
            following = _next_candidate(entries, tried, depleted, effort)
            if following is None:
                return _result(
                    logical_call_id, requested, applied, attempts,
                    ok=False, outcome="no_candidate",
                    failure_kind=QUOTA_EXHAUSTED,
                    reason="额度耗尽且没有其他已启用的候选，停止转移",
                    output=str(runner_result.get("output") or ""),
                    runner_result=runner_result,
                )
            selection = following
            continue

        if failure_kind == TIMEOUT_OR_UNKNOWN:
            return _result(
                logical_call_id, requested, applied, attempts,
                ok=False, outcome=TIMEOUT_OR_UNKNOWN,
                failure_kind=TIMEOUT_OR_UNKNOWN,
                reason="已发出请求但结果未知；停止并等待人工确认/恢复，不自动重放",
                output=str(runner_result.get("output") or ""),
                runner_result=runner_result,
                needs_manual_recovery=True,
            )

        # auth_failed / rate_limited / other: never switch account or model.
        return _result(
            logical_call_id, requested, applied, attempts,
            ok=False, outcome=failure_kind, failure_kind=failure_kind,
            reason=reason,
            output=str(runner_result.get("output") or ""),
            runner_result=runner_result,
        )
