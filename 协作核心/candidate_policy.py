"""Advisory eligibility, never a dispatcher or a brand-based model ranking.

Caller owns evidence verification and permissions. Observations are supplied
independent acceptance records, not worker claims. No account/settings writes.
"""
from resource_state import ResourceSample, decide


IDENTITY_FIELDS = ("account", "model", "executor", "preset", "version")


def assess(candidate, task, resource, observations, *, resource_identity=None):
    """Return eligible/calibration/hold for one exact candidate and task scope.

    Passed evidence must cover the requested input/output size and risk. A
    failure does not blacklist a model; insufficient proof permits only a
    separate low-risk calibration. Unknown cost is never treated as free.
    """
    for field in IDENTITY_FIELDS:
        if not isinstance(candidate.get(field), str) or not candidate[field].strip():
            raise ValueError("complete candidate identity required")
    if type(candidate.get("ready")) is not bool:
        raise ValueError("explicit readiness required")
    risk = task.get("risk")
    if risk not in ("low", "high") or not isinstance(task.get("kind"), str) or not task["kind"].strip():
        raise ValueError("explicit task kind and risk required")
    for field in ("input_tokens", "output_tokens"):
        if type(task.get(field)) is not int or task[field] < 0:
            raise ValueError("nonnegative task token estimates required")
    if (not isinstance(resource, ResourceSample) or resource.model != candidate["model"]
            or resource.account != candidate["account"]):
        raise ValueError("resource identity mismatch")
    if (resource.input_tokens != task["input_tokens"] or
            resource.output_reserve != task["output_tokens"]):
        raise ValueError("resource reservation must match task estimate")
    if not isinstance(observations, list):
        raise ValueError("observations must be a list")
    status = decide(resource)
    result = dict(identity={k: candidate[k] for k in IDENTITY_FIELDS},
                  decision="hold", reason="not_ready", resource=status,
                  cost="unknown", evidence=[], automatic_dispatch=False)
    if not candidate["ready"]:
        return result
    if (not isinstance(resource_identity, dict) or
            any(resource_identity.get(k) != candidate[k] for k in IDENTITY_FIELDS)):
        result["reason"] = "resource_binding_unverified"
        return result
    if not status["dispatch"]:
        result["reason"] = status["reason"]
        return result
    for observed in observations:
        if not isinstance(observed, dict):
            raise ValueError("observation must be an object")
        if (any(observed.get(k) != candidate[k] for k in IDENTITY_FIELDS)
                or observed.get("kind") != task["kind"]):
            continue
        if (observed.get("status") != "accepted" or observed.get("independent") is not True
                or observed.get("current") is not True):
            continue
        if observed.get("risk") not in ("low", "high"):
            continue
        if risk == "high" and observed["risk"] != "high":
            continue
        sizes = (observed.get("input_tokens"), observed.get("output_tokens"))
        if any(type(size) is not int or size < 0 for size in sizes):
            continue
        if sizes[0] < task["input_tokens"] or sizes[1] < task["output_tokens"]:
            continue
        reference = observed.get("reference")
        if isinstance(reference, str) and reference.strip():
            result["evidence"].append(reference)
    if result["evidence"]:
        result.update(decision="eligible", reason="matching_independent_evidence")
    elif risk == "low":
        result.update(decision="calibration", reason="independent_capability_evidence_needed")
    else:
        result["reason"] = "high_risk_capability_unproven"
    return result
