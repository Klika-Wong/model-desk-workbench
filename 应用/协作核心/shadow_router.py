"""Offline model recommendation from caller-supplied snapshots. No dispatcher or host access."""
from decimal import Decimal

from candidate_policy import assess
from pricing_catalog import Price
from resource_state import choose_thinking


# Classification is by the operator's structured task kind, never by model brand
# or untrusted words found in task contents.
TIERS = {
    "smoke": ("lightweight", "low", ("off", "low")),
    "echo": ("lightweight", "low", ("off", "low")),
    "log_summary": ("lightweight", "low", ("low", "medium")),
    "routine_edit": ("standard", "low", ("medium",)),
    "cross_module_debug": ("high_capability", "high", ("high", "xhigh", "max")),
    "critical_review": ("critical_review", "high", ("high", "xhigh", "max")),
}


def _labels(value):
    if not isinstance(value, (list, tuple)) or any(not isinstance(v, str) or not v for v in value):
        raise ValueError("expected a list of explicit names")
    return set(value)


def _evaluate(entry, effort, *, task, needs, override, checks, observations, catalog, at):
    host, model = entry["host"], entry["native_model"]
    caps = entry["capabilities"]
    result = dict(host=host, model=model, effort=effort, eligible=False)

    def skip(reason):
        return dict(result, reason=reason)

    if any(result[k] != v for k, v in override.items()):
        return skip("explicit_selection_mismatch")
    if entry.get("enabled") is not True or caps.get("ready") is not True:
        return skip("model_unavailable")
    levels = _labels(caps.get("effort_options", []))
    if effort not in levels:
        return skip("effort_unavailable")
    choose_thinking(effort, levels)
    if task["kind"] not in _labels(caps.get("tasks", [])):
        return skip("capability_mismatch")
    if not _labels(task["tools"]) <= _labels(caps.get("tools", [])):
        return skip("tool_mismatch")
    if entry.get("quota_status") != "available":
        return skip("quota_exhausted" if entry.get("quota_status") == "exhausted" else "quota_unknown")
    check = checks.get((entry["id"], effort), {})
    if check.get("allow") is not True or not _labels(task["permissions"]) <= _labels(check.get("permissions", [])):
        return skip("permission_denied")
    sample = check.get("sample")
    if sample is None or not sample.quota_verified or sample.remaining_quota is None or not sample.request_quota:
        return skip("quota_unknown")
    candidate = dict(account=entry["account_ref"], model=model, executor=host, preset=effort,
                     ready=True, version=caps["version"])
    verdict = assess(candidate, needs, sample, observations, resource_identity=check.get("identity"))
    if verdict["decision"] != "eligible":
        return skip(verdict["reason"])
    version = catalog.snapshot(host, model, caps.get("billing_plan"), at)
    if not version:
        return skip("price_unknown")
    # The plan must supply overlapping meters explicitly when a price requires them.
    estimate = Price(**version).estimate(task)
    if estimate is None:
        return skip("usage_unknown")
    if estimate["unit"] != task["currency"]:
        return skip("currency_mismatch")
    latency = check.get("latency_ms")
    if type(latency) is not int or latency < 0:
        return skip("latency_unknown")
    return dict(result, eligible=True, reason=verdict["reason"], estimate=estimate, latency_ms=latency,
                price_version=version["effective_from"])


def recommend(task, entries, *, checks, observations, catalog, at, override=None):
    """No mutation, probes, or dispatch. Treat missing evidence as a reason to abstain."""
    override = {} if override is None else override
    if not isinstance(override, dict) or set(override) - {"host", "model", "effort"}:
        raise ValueError("invalid explicit selection")
    if any(not isinstance(value, str) or not value.strip() for value in override.values()):
        raise ValueError("empty explicit selection")
    if task.get("kind") not in TIERS:
        raise ValueError("explicit task classification required")
    tier, risk, efforts = TIERS[task["kind"]]
    needs = dict(kind=task["kind"], risk=risk, input_tokens=task["input_tokens"], output_tokens=task["output_tokens"])
    if "effort" in override:
        efforts = (override["effort"],)
    candidates = []
    for entry in entries:
        for effort in efforts:
            try:
                result = _evaluate(entry, effort, task=task, needs=needs, override=override,
                                   checks=checks, observations=observations, catalog=catalog, at=at)
            except (AttributeError, KeyError, TypeError, ValueError):
                result = dict(eligible=False, reason="invalid_or_incomplete_evidence")
            candidates.append(result)
    eligible = [row for row in candidates if row["eligible"]]
    selected = None
    reason = "explicit_selection_unavailable" if override else "no_eligible_candidate"
    if eligible:
        best = min(eligible, key=lambda row: (Decimal(row["estimate"]["amount"]), row["latency_ms"],
                                              efforts.index(row["effort"]), row["host"], row["model"]))
        selected = {key: best[key] for key in ("host", "model", "effort")}
        reason = "lowest_estimated_cost_then_latency"
    return dict(mode="shadow", tier=tier, recommended=selected, reason=reason, candidates=candidates)


def audit(route, *, sink, **snapshot):
    """Only selections and rationale reach the caller's log. Never include output or account data."""
    comparison = recommend(**snapshot)
    actual = None
    if any(item.get("outcome") != "blocked" for item in route["failover_attempts"]):
        actual = {key: route["applied_config"].get(key) for key in ("host", "model", "effort")}
    sink(dict(comparison, actual=actual, logical_call_id=route["logical_call_id"]))
