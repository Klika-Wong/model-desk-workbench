"""Stream task-call measurements from the project ledger."""
from datetime import datetime
from itertools import chain
import json

from call_ledger import apply_usage_corrections, undispatched


def call_tokens(result):
    values = {}
    for item in result.get("observations", ()):
        metric = item["metric"]
        if metric not in ("input_tokens", "output_tokens"):
            continue
        value = item["value"]
        if metric in values or item["quality"] != "actual" or type(value) is not int:
            return None
        values[metric] = value
    if len(values) == 2:
        return values["input_tokens"] + values["output_tokens"]
    return None


def measured_result(row):
    """Use the same correction rules as the ledger and usage map."""
    return apply_usage_corrections(json.loads(row["result"] or "{}"),
                                   row["additional_native_usage"], row["resume_baseline"])


def record_total(rows):
    total = None
    for row in rows:
        amount = call_tokens(measured_result(row))
        if amount is None:
            return None
        total = (total or 0) + amount
    return total


def task_calls(db, run_id, connector):
    # Binary range includes exactly the IDs beginning with run_id + ":".
    task = "json_extract(metadata,'$.task_id')"
    yield from db.execute(f"""SELECT id,metadata,result,recorded_at,additional_native_usage,resume_baseline
        FROM dialogue_measured_calls
        WHERE {task}=? OR ({task}>=? AND {task}<?)""", (run_id, run_id + ":", run_id + ";"))
    if connector:
        yield from db.execute(f"""SELECT c.id,c.metadata,c.result,c.recorded_at,
               c.additional_native_usage,c.resume_baseline FROM agy_turns t
            JOIN agy_turn_calls l ON l.turn_id=t.id JOIN dialogue_measured_calls c ON c.id=l.call_id
            WHERE t.task_id=? AND {task}!=? AND ({task}<? OR {task}>=?)""",
            (run_id, run_id, run_id + ":", run_id + ";"))


def summarize_calls(db, run_id, stages, connector):
    unchecked = {attempt["call_id"] for stage in stages
                 for attempt in chain(stage.get("attempt_history", ()), (stage,)) if attempt.get("call_id")}
    groups = {}
    earliest = None
    for row in task_calls(db, run_id, connector):
        unchecked.discard(row["id"])
        result = measured_result(row)
        if undispatched(result):
            continue
        if connector:
            stamp = datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00"))
            if earliest is None or stamp < earliest:
                earliest = stamp
        meta = json.loads(row["metadata"])
        # A V6 row identifies a physical attempt. The route's final selection
        # is shared across attempts and only labels a logical call.
        physical = meta.get("record_origin") == "instrumented" and meta.get("usage_profile") == "v6-native-stream"
        applied = None if physical else result.get("applied_config")
        applied = applied if isinstance(applied, dict) else {}
        host, model = applied.get("host"), applied.get("model")
        host = host if isinstance(host, str) and host else meta["agent"]
        model = model if isinstance(model, str) and model else meta["model"]
        group = groups.get((host, model))
        if group is None:
            group = groups[(host, model)] = dict(host=host, model=model, calls=0, tokens=0)
        group["calls"] += 1
        if group["tokens"] is not None:
            amount = call_tokens(result)
            group["tokens"] = None if amount is None else group["tokens"] + amount
    by_model = [groups[key] for key in sorted(groups)]
    tokens = None
    if by_model and not unchecked and all(g["tokens"] is not None for g in by_model):
        tokens = sum(g["tokens"] for g in by_model)
    return by_model, tokens, earliest


def task_costs(calls, task_id):
    """Group physical attempts by category and unit without imputing missing amounts."""
    from decimal import Decimal, localcontext
    from pricing_catalog import CATEGORIES, accounting

    summary = {key: dict(known=None, unknown=0) for key in CATEGORIES}
    attempts = 0
    with localcontext() as ctx:
        ctx.prec = 72
        for call in calls:
            task = call["metadata"]["task_id"]
            if task != task_id and not task.startswith(task_id + ":"):
                continue
            if undispatched(call.get("result")):
                continue
            attempts += 1
            for category, item in accounting(call["metadata"], call.get("result") or {"observations": []}).items():
                group = summary[category]
                if item is None:
                    group["unknown"] += 1
                    continue
                if group["known"] is None:
                    group["known"] = {}
                amounts = group["known"]
                unit = item["unit"]
                amounts[unit] = format(Decimal(amounts.get(unit, "0")) + Decimal(item["amount"]), "f")
    return dict(attempts=attempts, categories=summary)


def task_receipts(ledger, task_id, handoff_run):
    """Explicit task/run association. Handoff counters may overlap measured calls."""
    with ledger.exchange.connect() as db:
        db.execute("BEGIN")
        calls = (dict(metadata=json.loads(row["metadata"]), result=measured_result(row))
                 for row in task_calls(db, task_id, connector=False))
        costs = task_costs(calls, task_id)
    return dict(costs=costs, handoff=ledger.handoff_receipts(handoff_run))
