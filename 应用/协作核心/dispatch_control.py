"""Operator-owned, per-project dispatch controls. Never take policy from a prompt."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from pricing_catalog import Price, PriceCatalog, checked_charges, decimal, instant
from resource_state import ResourceSample
from shadow_router import recommend


def directory(project):
    key = os.path.normcase(str(Path(project).resolve(strict=True)))
    return Path.home() / ".model-desk-workbench" / "dispatch" / hashlib.sha256(key.encode()).hexdigest()


def validate(policy):
    if not isinstance(policy, dict) or set(policy) - {"limits", "shadow", "pricing", "calibration", "continuation"}:
        raise ValueError("expected limits and/or shadow")
    if "pricing" in policy:
        PriceCatalog(Price(**row) for row in policy["pricing"]["prices"])
    if "limits" in policy:
        limits = policy["limits"]
        if set(limits) != {"currency", "cost", "retries", "elapsed_ms", "max_attempt_cost", "max_attempt_ms"}:
            raise ValueError("incomplete budget")
        for name in ("retries", "elapsed_ms", "max_attempt_ms"):
            if type(limits[name]) is not int or limits[name] < int(name == "max_attempt_ms"):
                raise ValueError(name)
        checked_charges({"billed": dict(amount=limits["cost"], unit=limits["currency"])})
        if decimal(limits["max_attempt_cost"]) <= 0:
            raise ValueError("positive reservation required")
    return policy


def configure(project, policy):
    folder = directory(project)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / uuid.uuid4().hex
    tmp.write_text(json.dumps(validate(policy)), encoding="utf-8")
    tmp.replace(folder / "policy.json")


def connect(folder):
    db = sqlite3.connect(folder / "attempts.sqlite")
    db.execute("""CREATE TABLE IF NOT EXISTS attempts (
        id INTEGER PRIMARY KEY, task TEXT, step TEXT, started INTEGER, data TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS by_task ON attempts(task, id)")
    return db


def report(project):
    folder = directory(project)
    if not (folder / "attempts.sqlite").exists():
        return []
    with closing(connect(folder)) as db:
        return [dict(json.loads(data), task=task, step=step, started_ms=started)
                for task, step, started, data in db.execute(
                    "SELECT task,step,started,data FROM attempts ORDER BY id DESC LIMIT 100")]


def compare(snapshot, pool, pins, review, *, project=None, calibration=None):
    try:
        now = datetime.now(timezone.utc).isoformat()
        if not instant(snapshot["as_of"]) <= now < instant(snapshot["expires"]):
            return dict(reason="stale_snapshot", recommended=None)
        checks = {}
        for row in snapshot["checks"]:
            key = row["id"], row["effort"]
            if key in checks:
                raise ValueError("duplicate resource sample")
            checks[key] = dict(row, sample=ResourceSample(**row["sample"]))
        task = snapshot["review"] if review else snapshot["task"]
        if review and task["kind"] != "critical_review":
            raise ValueError("review requires independent evidence")
        entries = pool.list_ordered_candidates()
        advice = recommend(task, entries, checks=checks,
                         observations=snapshot["observations"], at=now, override=pins,
                         catalog=PriceCatalog(Price(**item) for item in snapshot["prices"]))
        if calibration and advice.get("recommended"):
            try:
                from benefits.runtime import calibrate
                rank = calibrate(project, pool, task, entries, advice, calibration)
                advice["calibration"] = rank
                if rank["mode"] == "shadow":
                    advice["uncalibrated"] = advice["recommended"]
                    advice["recommended"] = dict(zip(("host", "model", "effort"), rank["selection"]))
                    advice["reason"] = "historical_completion_cost"
            except Exception:
                advice["calibration"] = dict(mode="capability_rules", reason="history_unavailable")
        return advice
    except Exception:
        return dict(reason="incomplete_snapshot", recommended=None)


def decision(result):
    from pool_router import classify_failure
    if result.get("result_unknown") or result.get("outcome_unknown"):
        return "dispatched_unconfirmed", "check_native_receipt"
    if result.get("ok") is True:
        if result.get("verdict") == "rejected":
            return "review_rejected", "inspect_review"
        return "completed_pending_review", "verify_output"
    kind, _ = classify_failure(result)
    if kind == "timeout_or_unknown":
        return "dispatched_unconfirmed", "check_native_receipt"
    if (result.get("cli_status") or {}).get("invocation") == "rejected":
        return "not_dispatched", "check_permissions"
    action = {"quota_exhausted": "authorized_fallback_only", "auth_failed": "renew_permission",
              "rate_limited": "wait_and_recheck"}.get(kind, "check_tool_or_connection")
    if result.get("capability_confirmed") is True:
        action = "request_authorized_review"
    return "execution_failed", action


def selection(value):
    return {k: value.get(k) for k in ("host", "model", "effort")}


class Control:
    def __init__(self, project, task, step, pool, *, pinned=True, review=False):
        self.project = project
        self.folder = directory(project)
        self.task, self.step = task, step
        self.pool, self.pinned, self.review = pool, pinned, review
        self.policy = {}
        try:
            raw = (self.folder / "policy.json").read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except (OSError, UnicodeError):
            self.policy = None
        else:
            try:
                from policy_review import effective
                self.policy = validate(effective(project, validate(json.loads(raw))))
            except Exception:
                self.policy = None

    def _reserve(self, db, limits, data):
        db.execute("BEGIN IMMEDIATE")
        now = time.time_ns() // 1000000
        rows = [(step, start, json.loads(value)) for step, start, value in db.execute(
            "SELECT step,started,data FROM attempts WHERE task=? ORDER BY id", (self.task,))]
        rows = [(s, t, r) for s, t, r in rows if not r.get("blocked")]
        if limits:
            previous = [r for s, _, r in rows if s == self.step]
            elapsed = now - rows[0][1] if rows else 0
            spent = sum((decimal(r["billed"]) for _, _, r in rows if "billed" in r), Decimal(0))
            held = sum((decimal(r["held"]) for _, _, r in rows), Decimal(0))
            reserve = decimal(limits["max_attempt_cost"])
            reason = None
            if any(r.get("currency") != limits["currency"] for _, _, r in rows):
                reason = "check_previous_charges"
            elif any(r["state"] == "dispatched_unconfirmed" and
                     (s == self.step or not r.get("in_progress")) for s, _, r in rows):
                reason = "check_native_receipt"
            elif len(previous) > limits["retries"]:
                reason = "retry_limit"
            elif elapsed < 0 or elapsed + limits["max_attempt_ms"] > limits["elapsed_ms"]:
                reason = "duration_limit"
            elif spent + held + reserve > decimal(limits["cost"]):
                reason = "cost_limit"
            data.update(currency=limits["currency"], held="0" if reason else limits["max_attempt_cost"],
                        before=dict(spent=format(spent, "f"), held=format(held, "f"), elapsed_ms=elapsed,
                                    step_attempts=len(previous), completed=sum(
                                        r["state"] == "completed_pending_review" for _, _, r in rows)))
            if reason:
                data.update(blocked=True, in_progress=False, state="not_dispatched", next_check=reason, actual=None)
        cursor = db.execute("INSERT INTO attempts(task,step,started,data) VALUES(?,?,?,?)",
                            (self.task, self.step, now, json.dumps(data)))
        db.commit()
        return cursor.lastrowid

    def wrap(self, execute):
        if self.policy == {}:
            return execute

        def guarded(candidate):
            if self.policy is None:
                return blocked("invalid_policy")
            limits = self.policy.get("limits")
            chosen = selection(candidate)
            pins = {k: v for k, v in chosen.items() if v and (self.pinned or k == "effort")}
            data = dict(actual=chosen, state="dispatched_unconfirmed", next_check="check_native_receipt",
                        held="0", in_progress=True)
            if "shadow" in self.policy:
                data["shadow"] = compare(self.policy["shadow"], self.pool, pins, self.review,
                                         project=self.project, calibration=self.policy.get("calibration"))
            try:
                with closing(connect(self.folder)) as db, localcontext() as ctx:
                    ctx.prec = 64
                    ident = self._reserve(db, limits, data)
            except Exception:
                return blocked("budget_unavailable") if limits else execute(candidate)
            if data.get("blocked"):
                return blocked(data["next_check"], data["before"])
            started = time.monotonic()
            try:
                result = execute(candidate)
            except BaseException:
                data["in_progress"] = False
                try:
                    with closing(connect(self.folder)) as db:
                        db.execute("UPDATE attempts SET data=? WHERE id=?", (json.dumps(data), ident))
                        db.commit()
                except sqlite3.Error:
                    pass
                raise
            try:
                data.update(in_progress=False, duration_ms=round((time.monotonic() - started) * 1000))
                data["state"], data["next_check"] = decision(result)
                if isinstance(result.get("applied_config"), dict):
                    data["actual"] = selection(dict(chosen, **result["applied_config"]))
                usage = result.get("usage") or {}
                data["usage"] = {k: usage[k] for k in ("input_tokens", "output_tokens",
                    "reasoning_tokens", "cache_read_tokens", "cache_write_tokens")
                    if type(usage.get(k)) is int and usage[k] >= 0}
                if limits:
                    try:
                        bill = checked_charges(result.get("charges", {})).get("billed")
                    except ValueError:
                        bill = None
                    if bill and bill["unit"] == limits["currency"] and data["state"] != "dispatched_unconfirmed":
                        data.update(billed=bill["amount"], held="0")
                with closing(connect(self.folder)) as db:
                    db.execute("UPDATE attempts SET data=? WHERE id=?", (json.dumps(data), ident))
                    db.commit()
            except Exception:
                # A lost settlement leaves the reservation unresolved. Never re-run the executor.
                pass
            return result
        return guarded


def rejected(project, task, step):
    """Record the operator verdict only after the workflow persisted it."""
    try:
        folder = directory(project)
        if not (folder / "attempts.sqlite").exists():
            return
        with closing(connect(folder)) as db:
            db.execute("BEGIN IMMEDIATE")
            for ident, raw in db.execute(
                    "SELECT id,data FROM attempts WHERE task=? AND step=? ORDER BY id DESC", (task, step)):
                data = json.loads(raw)
                if data.get("blocked"):
                    continue
                if data["state"] == "completed_pending_review":
                    data.update(state="review_rejected", next_check="inspect_review")
                    db.execute("UPDATE attempts SET data=? WHERE id=?", (json.dumps(data), ident))
                    db.commit()
                break
    except (OSError, sqlite3.Error, ValueError, KeyError):
        pass


def blocked(reason, summary=None):
    return dict(ok=False, dispatch_blocked=True, error="派发已停止 " + reason + " " +
                json.dumps(summary or {}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    op = parser.add_mutually_exclusive_group(required=True)
    op.add_argument("--configure", type=Path)
    op.add_argument("--report", action="store_true")
    args = parser.parse_args()
    if args.configure:
        configure(args.project, json.loads(args.configure.read_text(encoding="utf-8-sig")))
    else:
        print(json.dumps(report(args.project), ensure_ascii=False, indent=2))
