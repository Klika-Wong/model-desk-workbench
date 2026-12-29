"""Matched, receipt-only policy evaluation. No model or storage entry points."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
import json
import re

from call_ledger import CONTROLS
from .continuation import cache_metrics
from .matching import MIN_SAMPLES
from .outcomes import Outcome, count, distinct_tasks, known_sum, money, unique

POLICIES = ("recommendation", "split", "calibration", "continuation", "recovery")


def checked_controls(values):
    if not isinstance(values, tuple) or len(values) != len(CONTROLS) or any(
            not isinstance(x, str) or not re.fullmatch("[a-f0-9]{64}", x) for x in values):
        raise ValueError("complete task, prompt, rubric and environment controls required")
    return values


@dataclass(frozen=True)
class Case:
    task: Outcome
    controls: tuple[str, ...]  # call_ledger.comparison_key(record), without usage=True
    simple: bool
    expensive: bool
    lane: str = "production"

    def __post_init__(self):
        checked_controls(self.controls)
        if type(self.simple) is not bool or type(self.expensive) is not bool:
            raise ValueError("explicit task and price tier required")
        if self.lane not in {"production", "evaluation"}:
            raise ValueError("unknown accounting lane")


@dataclass(frozen=True)
class Targets:
    max_mean_ms: int
    min_quality: float
    min_first_pass: float
    min_hit_rate: float
    min_tasks: int = MIN_SAMPLES

    def __post_init__(self):
        count(self.max_mean_ms)
        if count(self.min_tasks) < MIN_SAMPLES or any(
                type(n) not in (float, int) or not 0 <= n <= 1
                for n in (self.min_quality, self.min_first_pass, self.min_hit_rate)):
            raise ValueError("invalid shadow targets")


def _cases(cases):
    rows = unique(cases, lambda case: case.task.task_id)
    distinct_tasks(c.task for c in rows)
    return rows


def _score(rows):
    tasks = [row.task for row in rows]
    calls = [c for t in tasks for c in t.calls]
    n = len(tasks)
    complete = all(t.complete and t.calls for t in tasks)
    accepted = sum(t.status == "accepted" for t in tasks)
    reviewed = sum(t.status in {"accepted", "rejected"} for t in tasks)
    actual = known_sum(t.total() for t in tasks)
    estimate = known_sum(t.total("estimate") for t in tasks)
    simple = [row for row in rows if row.simple]
    cache = cache_metrics(calls)
    failed = [c for t in tasks for c in t.calls if c.cause or t.status in {"failed", "rejected", "cancelled"}]
    # Overheads are subsets of the same total. A failed retry can appear in both breakdowns.
    phases = {p: known_sum(c.charge.actual for c in calls if c.phase == p) if complete else None
              for p in ("split", "handoff", "reload", "retry", "rework", "review", "tool")}
    return dict(tasks=n, calls=len(calls), accepted=accepted, reviewed=reviewed,
                quality=accepted/n, first_pass=sum(t.first_pass for t in tasks)/reviewed if reviewed else None,
                rework_rate=sum(any(c.phase == "rework" for c in t.calls) for t in tasks)/n,
                expensive_simple=sum(row.expensive for row in simple)/len(simple) if simple else None,
                elapsed_ms=sum(t.elapsed_ms for t in tasks), mean_ms=sum(t.elapsed_ms for t in tasks)/n,
                outcomes=dict(Counter(t.status for t in tasks)),
                failures=dict(Counter(c.cause for c in calls if c.cause)),
                actual=actual, estimate=estimate, incomplete_tasks=sum(not t.complete or not t.calls for t in tasks),
                unknown_bills=sum(c.charge.actual is None for c in calls),
                known_billed=known_sum(c.charge.actual for c in calls if c.charge.actual is not None),
                failed_spend=known_sum(c.charge.actual for c in failed) if complete else None,
                per_accepted=actual/accepted if accepted and actual is not None else None,
                phases=phases, **{key: cache[key] if complete else None for key in
                                  ("inputs", "outputs", "cached", "uncached", "hit_rate")})


def aggregate(cases):
    """Never pool categories, currencies or test and production attempts."""
    groups = defaultdict(list)
    for row in _cases(cases):
        groups[row.lane, row.task.cohort.kind, row.task.cohort.currency].append(row)
    return {key: _score(rows) for key, rows in groups.items()}


def _checks(before, after, targets, budget_ok):
    a, b = before["per_accepted"], after["per_accepted"]
    return dict(
        sample=before["tasks"] >= targets.min_tasks,
        complete=all(not arm["incomplete_tasks"] and not arm["outcomes"].get("pending")
                     and arm["inputs"] is not None and arm["outputs"] is not None for arm in (before, after)),
        cost=a is not None and b is not None and b < a and after["actual"] < before["actual"],
        latency=after["mean_ms"] <= targets.max_mean_ms,
        quality=after["quality"] >= targets.min_quality and after["first_pass"] is not None
                and after["first_pass"] >= targets.min_first_pass,
        cache=before["hit_rate"] is not None and after["hit_rate"] is not None
              and after["hit_rate"] >= targets.min_hit_rate,
        budget=budget_ok)


def settled_trial_cost(case):
    """A pending trial can accrue more spend even if all current calls have bills."""
    if case.lane != "evaluation" or case.task.status == "pending":
        return None
    return case.task.total()


def compare_batch(policy, before, after, targets, *, evaluation=(), budget=0):
    """One matched batch. The optional separate evaluation lane is never added to production."""
    if policy not in POLICIES:
        raise ValueError("unknown policy")
    before, after, evaluation = map(_cases, (before, after, evaluation))
    combined = before + after + evaluation
    if not before or len(_cases(combined)) != len(combined):
        raise ValueError("independent arms required")
    scopes = {(c.task.cohort.kind, c.task.cohort.currency) for c in combined}
    if len(scopes) != 1 or any(c.lane != "production" for c in before + after) or any(
            c.lane != "evaluation" for c in evaluation):
        raise ValueError("mixed categories, currencies or accounting lanes")
    kind, currency = scopes.pop()

    def controls(rows):
        return Counter((r.controls, r.simple) for r in rows)

    if controls(before) != controls(after):
        raise ValueError("unmatched comparison")
    old, new = _score(before), _score(after)
    budget = money(budget)
    settled = [settled_trial_cost(c) for c in evaluation]
    spend = known_sum(settled)
    trial_summary = dict(tasks=len(evaluation), budget=budget, spent=spend)
    if spend is None:
        known = known_sum(call.charge.actual for case in evaluation for call in case.task.calls
                          if call.charge.actual is not None)
        trial_summary.update(unsettled=settled.count(None), known_billed=known)
    checks = _checks(old, new, targets, budget is not None and spend is not None and spend <= budget)
    extra_misses = None
    if (policy == "continuation" and old["inputs"] == new["inputs"] and
            old["uncached"] is not None and new["uncached"] is not None):
        extra_misses = max(0, new["uncached"] - old["uncached"])
    return dict(schema=1, mode="shadow", policy=policy, kind=kind, currency=currency,
                extra_uncached=extra_misses,
                before=old, after=new, targets=asdict(targets), checks=checks, eligible=all(checks.values()),
                evaluation=trial_summary)


def export_report(report):
    """Decimal strings preserve billed precision. No raw calls, IDs or control digests."""
    def encode(value):
        if isinstance(value, Decimal):
            return format(value, "f")
        raise TypeError("non-aggregate value")
    return json.dumps(report, ensure_ascii=False, allow_nan=False, default=encode)


class ShadowPolicies:
    """Opt-in, process-local simulations only. No connection to live policy settings."""
    def __init__(self):
        self._history = {p: [None] for p in POLICIES}

    def preview(self, revision, policy, *args, **kwargs):
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("revision required")
        report = compare_batch(policy, *args, **kwargs)
        if report["eligible"]:
            self._history[policy].append(revision)
        return report

    def current(self, policy):
        return self._history[policy][-1]

    def disable(self, policy):
        if self.current(policy) is not None:
            self._history[policy].append(None)

    def rollback(self, policy):
        if len(self._history[policy]) > 1:
            self._history[policy].pop()
        return self.current(policy)
