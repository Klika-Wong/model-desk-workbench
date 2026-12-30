"""Task-scoped cost views. Only trusted, user-local policy supplies prices."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import json

from benefits.ledger import measured_result, task_calls
from call_ledger import undispatched
from pricing_catalog import CATEGORIES, Price, PriceCatalog, accounting, checked_charges


def pinned(project, host, model, at=None):
    from dispatch_control import directory
    try:
        data = json.loads((directory(project) / "policy.json").read_text(encoding="utf-8"))
        rows = data.get("pricing", {}).get("prices", [])
        versions = [Price(**p) for p in rows if (p["host"], p["native_model_id"]) == (host, model)]
        plans = {p.billing_plan for p in versions}
        if len(plans) != 1:
            return None
        return PriceCatalog(versions).snapshot(host, model, plans.pop(), at or datetime.now(timezone.utc).isoformat())
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return None


def charges(result):
    try:
        return checked_charges((result or {}).get("charges", {})) or None
    except (ValueError, AttributeError, TypeError):
        return None


def task_records(db, task, connector=False):
    seen = set()
    for row in task_calls(db, task, connector):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        result = measured_result(row)
        if undispatched(result):
            continue
        meta = json.loads(row["metadata"])
        if result:
            result["accounting"] = accounting(meta, result)
        yield dict(id=row["id"], metadata=meta, result=result, recorded_at=row["recorded_at"])


def physical(rows):
    for row in rows:
        result = row["result"]
        parts = [a for a in result.get("failover_attempts", ()) if a.get("call_id")]
        if row["metadata"].get("record_origin") == "single_run" and len(parts) > 1:
            for part in parts:
                yield part.get("accounting") or {}
        else:
            yield result.get("accounting") or {}


def totals(rows):
    items = list(physical(rows))
    answer = {}
    with localcontext() as ctx:
        ctx.prec = 80
        for category in CATEGORIES:
            units = defaultdict(Decimal)
            missing = 0
            for costs in items:
                value = costs.get(category)
                if value is None:
                    missing += 1
                else:
                    units[value["unit"]] += Decimal(value["amount"])
            answer[category] = dict(known={k: format(v, "f") for k, v in sorted(units.items())},
                                    unknown=missing)
    return dict(attempts=len(items), categories=answer)


def view(db, task, connector):
    rows = list(task_records(db, task, connector))
    return totals(rows)
