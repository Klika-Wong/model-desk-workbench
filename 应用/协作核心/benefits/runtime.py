"""Authorized local history projection. No crawling, training or extra model calls."""
from datetime import datetime, timezone
import hashlib
import json

from benefits.calibration import replay, shadow_rank
from benefits.outcomes import Cohort, join_run, distinct_tasks
from benefits.costs import task_records


def scope(task):
    tools = json.dumps(sorted(set(task["tools"])), separators=(",", ":"))
    return hashlib.sha256(tools.encode()).hexdigest()


def history(store, subjects):
    if not isinstance(subjects, list) or not 1 <= len(subjects) <= 500:
        raise ValueError("explicit run selection required")
    rows = []
    with store.ledger.exchange.connect() as db:
        db.execute("BEGIN")
        for spec in subjects:
            rid = spec["run_id"]
            run = store.get_run(rid)
            if run["run_id"] != rid:
                raise ValueError("wrong run")
            first = run["stages"][0]
            stage = (first.get("attempt_history") or [first])[0]
            cohort = Cohort(spec["kind"], stage["host"], stage["model"], stage["effort"],
                            scope(spec), spec["version"], spec["currency"])
            records = list(task_records(db, rid))
            phases = spec.get("overheads", {})
            if not isinstance(phases, dict) or not set(phases) <= {r["id"] for r in records} or any(
                    name not in ("tool", "split", "handoff", "reload") for name in phases.values()):
                raise ValueError("unknown receipt or overhead category")
            base = join_run(run, records, cohort, authorized=True)
            if any(call.call_id in phases and call.phase != "initial" for call in base.calls):
                raise ValueError("cannot relabel a retry, rework or review")
            rows.append(join_run(run, records, cohort, authorized=True, phases=phases) if phases else base)
    return distinct_tasks(rows)


def calibrate(project, pool, task, entries, advice, config):
    from v6_store import V6Store
    store = pool if isinstance(pool, V6Store) else V6Store(project)
    tasks = history(store, config["runs"])
    cohorts = {}
    for item in entries:
        caps = item.get("capabilities", {})
        for effort in caps.get("effort_options", ()):
            key = item["host"], item["native_model"], effort
            version = caps.get("version")
            if not version or key in cohorts:
                raise ValueError("ambiguous model version")
            cohorts[key] = Cohort(task["kind"], *key, scope(task), version, task["currency"])
    now = datetime.now(timezone.utc)
    split = datetime.fromisoformat(config["holdout"])
    basis = config.get("basis", "actual")
    result = shadow_rank(advice, tasks, cohorts, split, min_final_rate=config["min_final_rate"], basis=basis)
    for report in result["reports"]:
        checks = replay(tasks, cohorts[report["selection"]], split, now, basis=basis)
        report["holdout"] = {k: checks[k] for k in ("held_out", "scored", "bias", "mae")}
    # The holdout measures error. It never updates the model ranking.
    return json.loads(json.dumps(result, default=str, allow_nan=False))
