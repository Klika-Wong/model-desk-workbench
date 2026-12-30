"""Dry-run recovery policy. No executor, timers, retries, or persistent reservations."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from statistics import mean

from call_ledger import undispatched
from .outcomes import CAUSES, count, distinct_tasks, known_sum, money, native_cause, observed


@dataclass(frozen=True)
class Native:
    """Verified last native state for this physical invocation, not error text."""
    call_id: str
    status: str
    cause: str = "unknown"


@dataclass(frozen=True)
class Limits:
    currency: str
    cost: Decimal
    retries: int
    elapsed_ms: int

    def __post_init__(self):
        count(self.retries)
        count(self.elapsed_ms)
        if self.cost is None:
            raise ValueError("cost cap required")
        object.__setattr__(self, "cost", money(self.cost))


@dataclass(frozen=True)
class Proposal:
    candidate: dict  # #14 eligible candidate, including the effort
    currency: str
    max_cost: Decimal
    max_ms: int
    gate_allowed: bool
    confirmation_ok: bool
    side_effect_free: bool
    pinned: bool
    capability_confirmed: bool = False
    stronger: bool = False


def inspect_call(row, native=None):
    """Return state and cause separately. A reservation alone proves neither success nor absence."""
    result = row.get("result") or {}
    outcome = result.get("outcome")
    ordinal = row["metadata"].get("attempt")
    if type(ordinal) is not int or ordinal < 1:
        return "dispatched_unconfirmed", "unknown"
    cause = native_cause(row)
    uncertain = ("dispatched_unconfirmed", cause)
    verdict = (row.get("review") or {}).get("verdict")
    if native is not None:
        if native.call_id != row["id"] or native.cause not in CAUSES:
            return uncertain
        if native.cause != "unknown":
            if cause not in {"unknown", "timeout", native.cause}:
                return uncertain
            cause = native.cause
        if native.status == "unknown":
            return "dispatched_unconfirmed", cause
        if native.status == "not_sent":
            if outcome == "completed" or observed(row, "requests") or verdict:
                return uncertain
            return "not_dispatched", cause
        if native.status not in {"completed", "failed", "cancelled"} or undispatched(result):
            return uncertain
        if outcome == "completed" and native.status != "completed":
            return uncertain
        outcome = native.status
    elif undispatched(result):
        if outcome == "completed" or verdict:
            return uncertain
        return "not_dispatched", cause
    elif outcome == "interrupted" or cause == "timeout" or result.get("result_unknown"):
        return uncertain
    if outcome == "completed":
        if verdict == "rejected":
            return "review_rejected", cause
        if verdict == "accepted":
            return "review_accepted", cause
        return "completed_pending_review", cause
    if verdict or outcome not in {"failed", "cancelled"}:
        return uncertain
    return "execution_failed", "cancelled" if outcome == "cancelled" else cause


def recover(task, row, limits, proposal, *, native=None, elapsed_ms):
    """Evaluate one fresh task snapshot. A positive decision is never permission to send."""
    state, cause = inspect_call(row, native)
    costs = [c.charge.actual for c in task.calls]
    recorded = sum(c.phase in {"retry", "rework"} for c in task.calls)
    # A zero-request receipt releases only the latest spend reservation. Its ordinal
    # still proves prior attempts, even when a partial export has no billable calls.
    ordinal = row["metadata"].get("attempt")
    valid_ordinal = type(ordinal) is int and ordinal > 0
    retries = max(recorded, ordinal - 1) if valid_ordinal else recorded
    coverage = task.complete and valid_ordinal and recorded == retries
    elapsed = max(task.elapsed_ms, count(elapsed_ms))
    spent = known_sum(x for x in costs if x is not None)
    summary = dict(completed_calls=sum(c.cause is None for c in task.calls),
                   unknown_costs=costs.count(None), coverage=coverage, spent=spent,
                   missing_retries=retries-recorded,
                   currency=task.cohort.currency, retries=retries, elapsed_ms=elapsed,
                   last_usage={k: observed(row, k) for k in ("input_tokens", "output_tokens",
                                                             "cache_read_tokens", "reasoning_tokens")})

    def stop(action, check):
        return dict(mode="shadow", state=state, cause=cause, action=action,
                    next_check=check, would_retry=False, summary=summary)

    # Never recover a different task, an earlier attempt, or an already resolved task.
    owner = row["metadata"]["task_id"]
    if owner != task.task_id and not owner.startswith(task.task_id + ":"):
        return stop("reconcile", "task_identity")
    if task.status in {"accepted", "cancelled"} or cause == "cancelled":
        return stop("closed", "no_dispatch")
    if state == "dispatched_unconfirmed":
        return stop("reconcile", "native_receipt_and_side_effects")
    if task.status == "rejected" and state == "completed_pending_review":
        state = "review_rejected"
    if state in {"completed_pending_review", "review_accepted"}:
        return stop("review", "final_acceptance")
    if state != "not_dispatched" and (not task.calls or task.calls[-1].call_id != row["id"]):
        return stop("reconcile", "latest_attempt")
    if retries >= limits.retries:
        return stop("stop", "retry_cap")
    if not coverage:
        return stop("stop", "verify_history")
    if state == "not_dispatched" and (task.calls or any(summary["last_usage"].values())):
        return stop("reconcile", "verify_zero_dispatch")
    if limits.currency != task.cohort.currency or None in costs:
        return stop("stop", "verify_spend")
    if spent >= limits.cost:
        return stop("stop", "cost_cap")
    if elapsed >= limits.elapsed_ms:
        return stop("stop", "time_cap")
    if cause == "revoked":
        return stop("stop", "reauthorize")
    if cause == "quota":
        return stop("wait_quota", "verify_quota_or_request_authorized_fallback")
    if cause == "tool":
        return stop("repair_tool", "check_tool_and_partial_results")
    if (proposal is None or proposal.gate_allowed is not True or proposal.confirmation_ok is not True
            or not isinstance(proposal.candidate, dict) or proposal.candidate.get("eligible") is not True):
        return stop("stop", "permission_and_confirmation")
    if type(proposal.pinned) is not bool:
        return stop("stop", "verify_pins")
    if proposal.side_effect_free is not True:
        return stop("reconcile", "side_effects")
    target = tuple(proposal.candidate.get(k) for k in ("host", "model", "effort"))
    if not all(isinstance(x, str) and x.strip() for x in target):
        return stop("stop", "candidate_identity")
    baseline = (task.cohort.host, task.cohort.model, task.cohort.effort)
    if state == "review_rejected" or cause == "capability":
        if not (proposal.capability_confirmed is True and proposal.stronger is True
                and cause == "capability" and proposal.pinned is False and target != baseline):
            return stop("manual_review", "verify_capability_and_pins")
        action = "propose_escalation"
        wait_ms = 0
    elif cause in {"connection", "timeout", "rate_limit"}:
        if target != baseline or (row["metadata"]["agent"], row["metadata"]["model"]) != target[:2]:
            return stop("stop", "preserve_selection")
        action = "backoff_same_selection"
        wait_ms = min(30000, 1000 * 2**min(retries, 5))
    else:
        return stop("manual_review", "diagnose_cause")
    if (proposal.currency != limits.currency or proposal.max_cost is None or proposal.max_ms is None):
        return stop("stop", "verify_bounds")
    if spent + money(proposal.max_cost) > limits.cost:
        return stop("stop", "projected_cost_cap")
    if elapsed + wait_ms + count(proposal.max_ms) > limits.elapsed_ms:
        return stop("stop", "projected_time_cap")
    return dict(mode="shadow", state=state, cause=cause, action=action, would_retry=True,
                selection=target, wait_ms=wait_ms, next_check="revalidate_before_reservation",
                max_additional_cost=money(proposal.max_cost), summary=summary)


def recovery_metrics(tasks, retry_edges):
    """Count extra distinct children per physical parent. Logs repeated verbatim are idempotent."""
    rows = distinct_tasks(tasks)
    if len({t.cohort.currency for t in rows}) > 1:
        raise ValueError("mixed currencies")
    owners = {c.call_id: t.task_id for t in rows for c in t.calls}
    order = {c.call_id: i for t in rows for i, c in enumerate(t.calls)}
    parents = {}
    for parent, child in retry_edges:
        if (parent == child or parent not in owners or owners.get(child) != owners[parent]
                or order[parent] >= order[child] or parents.setdefault(child, parent) != parent):
            raise ValueError("ambiguous recovery lineage")
    duplicates = sum(n-1 for n in Counter(parents.values()).values())
    successes = sum(t.status == "accepted" for t in rows)
    cost = known_sum(t.total() for t in rows)
    return dict(tasks=len(rows), successes=successes, success_rate=successes/len(rows) if rows else None,
                duplicate_dispatches=duplicates, mean_ms=mean(t.elapsed_ms for t in rows) if rows else None,
                currency=rows[0].cohort.currency if rows else None,
                cost_per_success=cost/successes if successes and cost is not None else None)
