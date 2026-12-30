"""Offline warm-session comparison. No prompts, account references, or executor."""
from dataclasses import dataclass
from decimal import Decimal
import re
from typing import Protocol

from .outcomes import Attempt, Outcome, count, distinct_tasks, known_sum, money, unique


def cache_metrics(calls):
    """Input-weighted hit rate. An unmeasured turn is not a cache miss."""
    calls = unique(calls, lambda a: a.call_id)
    currencies = {c.charge.currency for c in calls}
    if len(currencies) > 1:
        raise ValueError("mixed currencies")

    def total(field):
        values = [getattr(c, field) for c in calls]
        return sum(values) if values and None not in values else None

    inputs, cached = total("inputs"), total("cached")
    return dict(calls=len(calls), inputs=inputs, outputs=total("outputs"), cached=cached,
                uncached=inputs-cached if inputs is not None and cached is not None else None,
                hit_rate=cached/inputs if inputs and cached is not None else None,
                currency=next(iter(currencies), None),
                actual=known_sum(c.charge.actual for c in calls) if calls else None,
                estimate=known_sum(c.charge.estimate for c in calls) if calls else None)


def cache_by_turn(turns: list[tuple[int, Attempt]]):
    """Use native zero-based turn numbers within a session, not arrival order."""
    rows = unique(turns, lambda pair: pair[1].call_id)
    if len({c.charge.currency for _, c in rows}) > 1:
        raise ValueError("mixed currencies")
    return dict(initial=cache_metrics(c for i, c in rows if count(i) == 0),
                followup=cache_metrics(c for i, c in rows if i > 0))


@dataclass(frozen=True)
class Continuity:
    """Digests of the same task and its required handoff sets, including empty sets."""
    task: str
    rubric: str
    evidence: str
    blockers: str
    approvals: str

    def verified(self):
        return all(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
                   for value in vars(self).values())


class Price(Protocol):
    """Structural subset of #12 pricing_catalog.Price."""
    host: str
    native_model_id: str
    effective_from: str

    def estimate(self, counts, *, normalized: bool) -> dict | None: ...


@dataclass(frozen=True)
class Overhead:
    cost: Decimal
    ms: int


@dataclass(frozen=True)
class Forecast:
    price: Price
    currency: str
    effort: str
    handoff: Overhead
    tools: Overhead
    review: Overhead
    generation_ms: int
    cache_writes: int
    reasoning: int
    continuity: Continuity


def _remaining(plan, inputs, cached, outputs):
    if count(cached) + count(plan.cache_writes) > inputs or count(plan.reasoning) > outputs:
        raise ValueError("inconsistent inclusive counters")
    usage = dict(input_tokens=inputs, cache_read_tokens=cached, output_tokens=outputs,
                 cache_write_tokens=plan.cache_writes, reasoning_tokens=plan.reasoning)
    quote = plan.price.estimate(usage, normalized=True)
    if not quote or quote["unit"] != plan.currency or not re.fullmatch("[A-Z]{3}", plan.currency):
        raise ValueError("missing price or currency mismatch")
    parts = dict(generation=money(quote["amount"]), handoff=money(plan.handoff.cost),
                 tools=money(plan.tools.cost), review=money(plan.review.cost))
    if None in parts.values():
        raise ValueError("unknown overhead")
    elapsed = count(plan.generation_ms) + sum(count(x.ms) for x in (plan.handoff, plan.tools, plan.review))
    return dict(cost=known_sum(parts.values()), currency=plan.currency, parts=parts, latency_ms=elapsed,
                cached=cached, uncached=inputs-cached, output=outputs)


def compare(current, alternative, *, prefix, reusable, new_input, output, candidate,
            pinned, quality_ok, context_allowed, min_saving, max_extra_ms):
    """Only a shadow suggestion. All prior expenses are sunk. Never transfer a cache hit."""
    decision = dict(mode="shadow", action="continue")

    def keep(reason):
        return dict(decision, reason=reason)

    if pinned is not False:
        return keep("pinned_or_unknown")
    if quality_ok is not True or context_allowed is not True:
        return keep("quality_or_permission")
    try:
        for plan in (current, alternative):
            identity = (plan.price.host, plan.price.native_model_id, plan.effort)
            if not all(isinstance(value, str) and value.strip() and value == value.strip()
                       for value in identity):
                return keep("unknown_selection")
        if candidate.get("eligible") is not True or any((
            candidate["host"] != alternative.price.host,
            candidate["model"] != alternative.price.native_model_id,
            candidate["effort"] != alternative.effort,
            "price_version" in candidate and candidate["price_version"] != alternative.price.effective_from,
        )):
            return keep("ineligible_candidate")
        if not current.continuity.verified() or current.continuity != alternative.continuity:
            return keep("handoff_mismatch")
        if current.currency != alternative.currency or count(reusable) > count(prefix):
            return keep("incomparable")
        inputs = prefix + count(new_input)
        warm = _remaining(current, inputs, reusable, count(output))
        cold = _remaining(alternative, inputs, 0, output)
        saving = warm["cost"] - cold["cost"]
        decision.update(continuation=warm, switch=cold, saving=saving)
        if cold["latency_ms"] - warm["latency_ms"] > count(max_extra_ms):
            return keep("latency")
        floor = money(min_saving)
        if floor is None:
            return keep("uncertain")
        if saving <= 0 or saving < floor:
            return keep("insufficient_savings")
    except (AttributeError, KeyError, TypeError, ValueError):
        return keep("uncertain")
    return dict(decision, action="suggest_switch", reason="net_savings")


def compare_actual(current: Outcome, alternative: Outcome, source: Continuity, target: Continuity):
    """Compare matched, already completed replay arms, including review and all failed attempts."""
    rows = distinct_tasks([current, alternative])
    if (len(rows) != 2 or not source.verified() or source != target or
            current.cohort.kind != alternative.cohort.kind or
            current.cohort.currency != alternative.cohort.currency):
        raise ValueError("comparison requires independent matching arms")
    result = []
    for task in rows:
        metrics = cache_metrics(task.calls)
        if not task.complete or task.status == "pending":
            raise ValueError("incomplete comparison")
        result.append(dict(metrics, elapsed_ms=task.elapsed_ms, verdict=task.status,
                           first_pass=task.first_pass))
    return dict(continuation=result[0], switch=result[1])
