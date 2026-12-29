"""Frozen-window cost calibration for eligible candidates, never a dispatch gate."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from math import sqrt
from statistics import mean, stdev

from .matching import MIN_SAMPLES
from .outcomes import distinct_tasks, known_sum


def wilson(successes, n):
    if not n:
        return None
    z = 1.96
    p = successes / n
    center = p + z*z/(2*n)
    margin = z*sqrt((p*(1-p) + z*z/(4*n))/n)
    return [max(0, (center-margin)/(1+z*z/n)), min(1, (center+margin)/(1+z*z/n))]


def calibrate(tasks, cohort, cutoff, *, basis="actual", days=90, minimum=MIN_SAMPLES):
    if type(minimum) is not int or minimum < MIN_SAMPLES or days <= 0 or not cutoff.tzinfo:
        raise ValueError("invalid history window or sample floor")
    rows = [t for t in distinct_tasks(tasks) if t.cohort == cohort
            and cutoff - timedelta(days=days) <= t.end < cutoff]
    accepted = [t for t in rows if t.status == "accepted"]
    reviewed = [t for t in rows if t.status in ("accepted", "rejected")]
    first = sum(t.first_pass for t in accepted)
    n = len(reviewed)
    phases = Counter(c.phase for t in rows for c in t.calls)
    prices = [t.total(basis) for t in accepted]
    priced = [p for p in prices if p is not None]
    reason = ("version_unknown" if (cohort.version or "unknown").casefold() in {"unknown", "latest"} else
              "sparse" if len(accepted) < minimum else
              "incomplete_cost" if len(priced) != len(accepted) else None)
    # The price forecast is conditional on completion. Report wasted spend separately.
    return dict(sample=len(rows), reviewed=n, accepted=len(accepted), priced=len(priced),
                outcomes=dict(Counter(t.status for t in rows)),
                failures=dict(Counter(c.cause for t in rows for c in t.calls if c.cause)),
                first_pass_rate=first/n if n else None, first_pass_95=wilson(first, n),
                final_rate=len(accepted)/n if n else None, final_95=wilson(len(accepted), n),
                retries=phases["retry"], reworks=phases["rework"],
                rework_rate=sum(any(c.phase == "rework" for c in t.calls) for t in reviewed)/n if n else None,
                mean_ms=mean(t.elapsed_ms for t in reviewed) if n else None,
                basis=basis, currency=cohort.currency,
                completion_cost=known_sum(prices), all_cost=known_sum(t.total(basis) for t in rows),
                expected_cost=mean(priced) if reason is None else None,
                cost_standard_error=stdev(priced)/Decimal(len(priced)).sqrt() if len(priced) >= 2 else None,
                fallback=reason, mode="capability_rules" if reason else "shadow")


def replay(tasks, cohort, split, end, **options):
    """Predict only tasks started after the frozen cutoff, never tune on the holdout."""
    if split >= end:
        raise ValueError("empty holdout")
    rows = distinct_tasks(tasks)
    train = calibrate(rows, cohort, split, **options)
    forecast = train["expected_cost"]
    holdout = [t.total(train["basis"]) for t in rows
               if t.cohort == cohort and t.status == "accepted" and split <= t.start <= t.end < end]
    errors = [forecast - p for p in holdout if forecast is not None and p is not None]
    return dict(training=train, held_out=len(holdout), scored=len(errors),
                bias=mean(errors) if errors else None,
                mae=mean(abs(e) for e in errors) if errors else None)


def shadow_rank(recommendation, tasks, cohorts, cutoff, *, min_final_rate, **options):
    """Re-rank only a fully comparable set of #14 eligible rows. Preserve overrides."""
    if not 0 <= min_final_rate <= 1:
        raise ValueError("invalid quality floor")
    rows = distinct_tasks(tasks)
    eligible = [r for r in recommendation["candidates"] if r.get("eligible") is True]
    reports = []
    scopes = set()
    for row in eligible:
        key = (row["host"], row["model"], row["effort"])
        cohort = cohorts.get(key)
        if not cohort or key != (cohort.host, cohort.model, cohort.effort):
            return dict(mode="capability_rules", reason="unknown_cohort", reports=reports)
        scopes.add((cohort.kind, cohort.tools, cohort.currency))
        report = calibrate(rows, cohort, cutoff, **options)
        reports.append(dict(selection=key, **report))
    if len(scopes) != 1 or any(r["fallback"] for r in reports):
        return dict(mode="capability_rules", reason="incomparable_or_sparse", reports=reports)
    qualified = [r for r in reports if r["final_95"][0] >= min_final_rate]
    if not qualified:
        return dict(mode="capability_rules", reason="quality_uncertain", reports=reports)
    best = min(qualified, key=lambda r: (r["expected_cost"], r["mean_ms"]))
    return dict(mode="shadow", selection=best["selection"], reports=reports)
