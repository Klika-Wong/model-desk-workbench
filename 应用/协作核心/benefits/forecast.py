"""Pre-switch quote and audited session cache split, with no model access."""
import json

from benefits.continuation import Continuity, Forecast, Overhead, compare, cache_by_turn
from benefits.costs import pinned, task_records
from benefits.outcomes import Attempt, ledger_charge, observed
from pricing_catalog import Price


def forecast(store, run, policy):
    from dispatch_control import compare as eligible
    quote = policy["continuation"]
    keep = dict(action="continue")
    if not run["allow_failover"] or run.get("execution_policy", {}).get("explicit_inputs"):
        return dict(keep, reason="pinned_or_unknown")
    stage = next(s for s in run["stages"] if s["stage_id"] == quote["stage_id"])
    if (run["run_id"] != quote["run_id"] or run["updated_at"] != quote["updated_at"]
            or run.get("pending_acceptance") or stage["state"] in ("pending_recovery", "running")):
        return dict(keep, reason="stale_or_unconfirmed")
    if quote["switch_authorized"] is not True:
        return dict(keep, reason="pinned_or_unknown")
    candidate = quote["alternative"]
    if any(not isinstance(candidate[k], str) for k in ("host", "model", "effort")):
        raise ValueError("invalid alternative")
    target = {k:candidate[k] for k in ("host", "model", "effort")}
    if all(stage[k] == v for k, v in target.items()):
        return dict(keep, reason="same_selection")
    shadow = eligible(policy["shadow"], store, target, False)
    choices = [r for r in shadow.get("candidates", []) if r.get("eligible")]
    if len(choices) != 1:
        return dict(keep, reason=shadow.get("reason") if not choices else "ineligible_candidate")

    def plan(model, terms):
        price = pinned(store.project, model["host"], model["model"])
        if not price:
            raise ValueError("no unique plan")
        return Forecast(Price(**price), price["currency"], model["effort"],
                        *(Overhead(**terms[k]) for k in ("handoff", "tools", "review")),
                        terms["generation_ms"], terms["cache_writes"], terms["reasoning"],
                        Continuity(**terms["continuity"]))

    current, other = plan(stage, quote["current"]), plan(target, candidate)
    if not any(Price(**p) == other.price for p in policy["shadow"]["prices"]):
        return dict(keep, reason="price_mismatch")
    if current.currency != policy["shadow"]["task"]["currency"]:
        return dict(keep, reason="incomparable")
    params = {k:quote[k] for k in ("prefix", "reusable", "new_input", "output", "quality_ok",
                                    "context_allowed", "min_saving", "max_extra_ms")}
    if (params["prefix"] + params["new_input"] != policy["shadow"]["task"]["input_tokens"]
            or params["output"] != policy["shadow"]["task"]["output_tokens"]):
        return dict(keep, reason="scope_changed")
    answer = compare(current, other, candidate=choices[0], pinned=False, **params)
    return dict(answer, target=target)


def cache_split(store, rid):
    turns, unknown = [], 0
    with store.ledger.exchange.connect() as db:
        for row in task_records(db, rid):
            m = row["metadata"]
            bucket = m.get("session_load")
            if not row["result"] or bucket not in ("initial", "followup") or m["agent"] != "codex":
                unknown += 1
                continue
            amounts = row["result"]["accounting"]
            units = {v["unit"] for k, v in amounts.items() if k in ("price_estimate","billed") and v}
            if len(units) > 1:
                raise ValueError("incomparable currencies")
            charge = ledger_charge(row["result"], next(iter(units), "unknown"))
            turns.append((int(bucket == "followup"), Attempt(
                row["id"], "initial", charge, inputs=observed(row, "input_tokens"),
                cached=observed(row, "cache_read_tokens"), outputs=observed(row, "output_tokens"))))
    return dict(cache_by_turn(turns), unclassified=unknown)


def insight(store, run):
    from dispatch_control import directory
    from policy_review import active, effective
    try:
        policy = json.loads((directory(store.project) / "policy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        policy = {}
    report = {}
    try:
        report["cache"] = cache_split(store, run["run_id"])
    except (ValueError, TypeError, KeyError):
        report["cache"] = None
    try:
        versions = active(store.project)
        policy = effective(store.project, policy)
        report["evaluations"] = [v["report"] for v in versions.values() if v and
                                 run["run_id"] in v["runs"]]
        if "continuation" in policy and policy["continuation"]["run_id"] == run["run_id"]:
            if versions.get("continuation", True):
                report["quote"] = forecast(store, run, policy)
            else:
                report["quote"] = dict(action="continue", reason="disabled")
    except Exception:
        report["quote"] = dict(action="continue", reason="uncertain")
    return json.loads(json.dumps(report, default=str, allow_nan=False))
