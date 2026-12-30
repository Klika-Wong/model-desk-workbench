"""Offline projection of authorized V6 snapshots and decoded CallLedger receipts.

No store is opened here. Call IDs are physical IDs, never the shared route ID.
The caller supplies the already priced, single-currency calls from accounting.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re

from call_ledger import executed_candidates, undispatched

PHASES = {"initial", "split", "handoff", "retry", "rework", "review", "reload", "tool"}
CAUSES = {"connection", "timeout", "tool", "quota", "revoked", "capability", "cancelled",
          "rate_limit", "unknown"}
NATIVE_CAUSES = {"timeout_or_unknown": "timeout", "auth_failed": "revoked",
                 "quota_exhausted": "quota", "rate_limited": "rate_limit"}


def money(value):
    if value is None:
        return None
    if type(value) is Decimal and value.is_finite() and value >= 0:
        return value
    if type(value) not in (str, int) or not re.fullmatch(r"[0-9]{1,48}(?:\.[0-9]{1,36})?", str(value)):
        raise ValueError("non-negative decimal amount required")
    return Decimal(value)


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("non-negative integer required")
    return value


def known_sum(values):
    values = list(values)
    return None if None in values else sum(values, Decimal(0))


@dataclass(frozen=True)
class Cohort:
    kind: str
    host: str
    model: str
    effort: str
    tools: str
    version: str | None
    currency: str

    def __post_init__(self):
        if not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise ValueError("expected a single monetary currency")
        for label in (self.kind, self.host, self.model, self.effort, self.tools, self.version or "unknown"):
            if not re.fullmatch(r"[\w./:+-]{1,128}", label):
                raise ValueError("use public category labels, not free text")


@dataclass(frozen=True)
class Charge:
    currency: str
    actual: Decimal | None = None
    estimate: Decimal | None = None

    def __post_init__(self):
        for key in ("actual", "estimate"):
            object.__setattr__(self, key, money(getattr(self, key)))


@dataclass(frozen=True)
class Attempt:
    call_id: str
    phase: str
    charge: Charge
    cause: str | None = None
    # Inclusive input. Use only corrected per-turn counters, never a session total.
    inputs: int | None = None
    cached: int | None = None
    outputs: int | None = None

    def __post_init__(self):
        if not self.call_id or self.phase not in PHASES or self.cause not in CAUSES | {None}:
            raise ValueError("invalid attempt or classification")
        for value in (self.inputs, self.cached, self.outputs):
            if value is not None:
                count(value)
        if self.cached is not None and self.inputs is not None and self.cached > self.inputs:
            raise ValueError("cached input exceeds inclusive input")


def unique(items, key):
    index = {}
    for item in items:
        if index.setdefault(key(item), item) != item:
            raise ValueError("conflicting physical call or task snapshot")
    return tuple(index.values())


@dataclass(frozen=True)
class Outcome:
    task_id: str
    cohort: Cohort
    start: datetime
    end: datetime
    status: str
    calls: tuple[Attempt, ...]
    complete: bool = True

    def __post_init__(self):
        if not self.task_id or not self.start.tzinfo or not self.end.tzinfo or self.end < self.start:
            raise ValueError("invalid task or observation interval")
        if self.status not in {"accepted", "rejected", "failed", "cancelled", "pending"}:
            raise ValueError("unknown task status")
        object.__setattr__(self, "calls", unique(self.calls, lambda c: c.call_id))
        if any(c.charge.currency != self.cohort.currency for c in self.calls):
            raise ValueError("mixed currencies")

    @property
    def elapsed_ms(self):
        return round((self.end - self.start).total_seconds() * 1000)

    @property
    def first_pass(self):
        return self.complete and bool(self.calls) and self.status == "accepted" and not any(
            c.phase in {"retry", "rework"} or c.cause for c in self.calls)

    def total(self, basis="actual"):
        if basis not in {"actual", "estimate"}:
            raise ValueError("unknown cost basis")
        if self.complete and self.calls:
            return known_sum(getattr(c.charge, basis) for c in self.calls)
        return None


def distinct_tasks(tasks):
    rows = unique(tasks, lambda t: t.task_id)
    ids = Counter(c.call_id for t in rows for c in t.calls)
    if any(n > 1 for n in ids.values()):
        raise ValueError("one physical call attributed to several tasks")
    return rows


def native_cause(record):
    result = record.get("result") or {}
    attempts = executed_candidates(result.get("failover_attempts"))
    # V6 records one row per *entered* candidate and repeats the route on each.
    meta = record["metadata"]
    i = meta["attempt"] - 1
    if 0 <= i < len(attempts):
        item = attempts[i]
        if (item["host"], item["model"]) == (meta["agent"], meta["model"]):
            return NATIVE_CAUSES.get(item.get("failure_kind"), "unknown")
    return "unknown"


def observed(record, metric):
    values = [o for o in (record.get("result") or {}).get("observations", ())
              if o["metric"] == metric]
    if len(values) == 1 and values[0]["quality"] == "actual":
        return count(values[0]["value"])
    return None


def ledger_charge(result, currency):
    """Read decoded #12 accounting only. Never convert credits or infer a bill from usage."""
    accounting = result.get("accounting") or {}

    def amount(category):
        item = accounting.get(category)
        return item.get("amount") if item and item.get("unit") == currency else None

    return Charge(currency, amount("billed"), amount("price_estimate"))


def _route_coverage(rows, stage_routes):
    """Prove every entered position has its own receipt in the same V6 logical call."""
    positions, physical, required = {}, {}, {}
    for cid, meta, result in rows:
        logical = result.get("logical_call_id")
        if not isinstance(logical, str) or not logical.strip():
            logical = None  # Never borrow an orphan's charge to fill another route.
        route = (meta["task_id"], meta["phase"], logical, None if logical else cid)
        ordinal = meta["attempt"]
        if type(ordinal) is not int or ordinal < 1:
            return False
        if physical.setdefault(cid, (route, ordinal)) != (route, ordinal):
            return False
        slots = positions.setdefault(route, {})
        receipt = (cid, meta["agent"], meta["model"])
        if slots.setdefault(ordinal, receipt) != receipt:
            return False
        for declared in (result.get("failover_attempts"), stage_routes.get(cid)):
            if declared is None:
                continue
            if not isinstance(declared, list):
                return False
            entered = executed_candidates(declared)
            if len(entered) + sum(isinstance(a, dict) and a.get("outcome") == "blocked"
                                  for a in declared) != len(declared):
                return False
            for index, candidate in enumerate(entered, 1):
                selection = (candidate["host"], candidate["model"])
                if required.setdefault((route, index), selection) != selection:
                    return False
    # Positive unique ordinals are contiguous iff their count equals the maximum.
    if any(len(slots) != max(slots) for slots in positions.values()):
        return False
    return all(positions[route].get(i, ())[1:] == selection
               for (route, i), selection in required.items())


def join_run(run, records, cohort, charges=None, *, authorized=False, phases=None, causes=None, usage=None):
    """Join an entire V6 run. Sidecars keyed by physical ID may refine coarse native fields."""
    if authorized is not True:
        raise PermissionError("authorized aggregate use required")
    rid, stages = run["run_id"], run["stages"]
    targets = {rid, *(rid + ":" + s["stage_id"] for s in stages)}
    expected, repairs, retries = {}, set(), set()
    stage_routes, route_rows = {}, []
    complete = bool(stages)
    for stage in stages:
        history = stage.get("attempt_history", [])
        if len(history) + 1 != stage.get("attempt", 1):
            complete = False
        previous = None
        for item in [*history, stage]:
            cid = item.get("call_id")
            if cid:
                expected[cid] = rid + ":" + stage["stage_id"]
                stage_routes[cid] = item.get("failover_attempts")
                if previous:
                    (repairs if previous == "rejected" else retries).add(cid)
            elif item.get("state") in {"accepted", "rejected", "submitted"}:
                complete = False
            previous = item.get("state")

    calls = []
    owners = {}
    for row in records:
        meta, cid = row["metadata"], row["id"]
        if meta["task_id"] not in targets:
            continue
        result = row.get("result") or {}
        if undispatched(result):
            continue
        route_rows.append((cid, meta, result))
        if owners.setdefault(cid, meta["task_id"]) != meta["task_id"]:
            raise ValueError("conflicting call ownership")
        if not result:
            complete = False
        phase = (phases or {}).get(cid)
        if phase is None:
            if cid in repairs or meta["phase"] == "repair":
                phase = "rework"
            elif cid in retries or meta["attempt"] > 1:
                phase = "retry"
            else:
                phase = {"review": "review", "plan": "split"}.get(meta["phase"], "initial")
        cause = None
        if result.get("outcome") != "completed" or cid in (causes or {}):
            cause = (causes or {}).get(cid, native_cause(row))
            if run["state"] == "cancelled" and result.get("outcome") == "interrupted":
                cause = "cancelled"
        # Other providers may have exclusive input. Consume normalized counters from #5.
        counters = (usage or {}).get(cid)
        if counters is None:
            inclusive = meta["agent"] == "codex" or meta.get("usage_profile") == "inclusive-native-v1"
            counters = (observed(row, "input_tokens") if inclusive else None,
                        observed(row, "cache_read_tokens"), observed(row, "output_tokens"))
        charge = (charges or {}).get(cid) or ledger_charge(result, cohort.currency)
        calls.append(Attempt(cid, phase, charge, cause, *counters))

    complete = complete and all(owners.get(cid) == task for cid, task in expected.items())
    complete = complete and _route_coverage(route_rows, stage_routes)
    status = run["state"]
    if status == "accepted":
        # An executor success, stale review or outstanding merge is not a final verdict.
        if not stages or run.get("pending_acceptance") or any(
            s["state"] != "accepted" or not s.get("call_id") or
            (s.get("acceptance_receipt") or {}).get("call_id") != s["call_id"] for s in stages
        ):
            status = "pending"
    elif status not in {"rejected", "failed", "cancelled"}:
        status = "pending"
    return Outcome(rid, cohort, datetime.fromisoformat(run["created_at"]),
                   datetime.fromisoformat(run["updated_at"]), status, tuple(calls), complete)
