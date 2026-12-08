"""Project-local call metadata for future controlled comparisons; no transcripts.

Native counters remain observations, never a universal token total. Runtime
records live in the existing project connector DB, outside Model Desk records.
"""
import json
import math
import re
import uuid
from datetime import datetime, timedelta, timezone

from project_connector import Exchange

METRICS = {"input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens",
           "cache_write_tokens", "duration_ms", "requests"}
CONTROLS = ("task_digest", "prompt_digest", "rubric_digest", "environment_digest")
REQUIRED = {"task_id", "phase", "attempt", "agent", "model", "usage_profile"}
OPTIONAL = set(CONTROLS) | {"configuration_digest", "task_kind", "difficulty", "executor", "version", "thinking", "experiment_id", "arm", "account_alias", "record_origin"}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identifier(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError("invalid metadata identifier")


_FORBIDDEN_CRED_RE = re.compile(
    r"(token|password|passwd|pwd|cookie|secret|api[_-]?key|authorization|bearer)",
    re.IGNORECASE,
)


def _assert_no_credentials(obj) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _FORBIDDEN_CRED_RE.search(str(k)):
                raise ValueError(f"credential key forbidden in ledger route: {k}")
            _assert_no_credentials(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_credentials(item)


class CallLedger:
    def __init__(self, project):
        self.exchange = Exchange(project)
        with self.exchange.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS call_records (
                id TEXT PRIMARY KEY, metadata TEXT NOT NULL, recorded_at TEXT NOT NULL,
                result TEXT, review TEXT)""")
            db.execute("""CREATE INDEX IF NOT EXISTS call_records_task
                          ON call_records(json_extract(metadata,'$.task_id'))""")
            db.execute("CREATE INDEX IF NOT EXISTS call_records_recorded_at ON call_records(recorded_at)")

            db.execute("""CREATE TABLE IF NOT EXISTS agy_turns (
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL, session TEXT NOT NULL,
                model TEXT NOT NULL, created_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS agy_turns_task ON agy_turns(task_id)")
            db.execute("CREATE INDEX IF NOT EXISTS agy_turns_session ON agy_turns(session)")
            db.execute("""CREATE TABLE IF NOT EXISTS agy_turn_calls (
                call_id TEXT PRIMARY KEY, turn_id TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS agy_turn_calls_turn ON agy_turn_calls(turn_id)")

    def reserve_agy_turn(self, task_id, session, model):
        turn = uuid.uuid4().hex
        with self.exchange.connect() as db:
            if not db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise ValueError("当前项目找不到该协作任务")
            db.execute("INSERT INTO agy_turns VALUES(?,?,?,?,?)",
                       (turn, task_id, session, model, datetime.now(timezone.utc).isoformat()))
        return turn

    def begin(self, call_id, metadata):
        identifier(call_id)
        if not isinstance(metadata, dict) or not REQUIRED <= set(metadata) or set(metadata) - REQUIRED - OPTIONAL:
            raise ValueError("metadata schema mismatch; no prompt or response bodies allowed")
        if type(metadata["attempt"]) is not int or metadata["attempt"] < 1:
            raise ValueError("positive attempt required")
        if metadata["phase"] not in {"unknown", "plan", "implement", "review", "repair", "calibration"}:
            raise ValueError("invalid phase")
        for key, value in metadata.items():
            if key == "attempt":
                continue
            if value is None and key in OPTIONAL:
                continue
            identifier(value)
            if (key in CONTROLS or key == "configuration_digest") and not re.fullmatch("[0-9a-f]{64}", value):
                raise ValueError("control fields require SHA256 or null")
        payload = encoded(metadata)
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT metadata FROM call_records WHERE id=?", (call_id,)).fetchone()
            if old and old[0] != payload:
                raise ValueError("conflicting call identity")
            if not old:
                db.execute("INSERT INTO call_records(id,metadata,recorded_at) VALUES (?,?,?)",
                           (call_id, payload, datetime.now(timezone.utc).isoformat()))
        return self.get(call_id)

    def finish(self, call_id, outcome, duration_ms, observations, *, route=None):
        if outcome not in {"completed", "failed", "interrupted"}:
            raise ValueError("invalid execution outcome")
        if duration_ms is not None and (type(duration_ms) not in (int, float) or not math.isfinite(duration_ms) or duration_ms < 0):
            raise ValueError("invalid duration")
        if not isinstance(observations, list):
            raise ValueError("observations must be a list")
        unique = {}
        for item in observations:
            if not isinstance(item, dict) or set(item) != {"id", "metric", "value", "quality", "source"}:
                raise ValueError("invalid observation schema")
            identifier(item["id"])
            identifier(item["source"])
            if item["metric"] not in METRICS or item["quality"] not in {"actual", "estimated", "unknown"}:
                raise ValueError("invalid measurement")
            value = item["value"]
            if item["quality"] == "unknown":
                if value is not None:
                    raise ValueError("unknown value must be null")
            elif type(value) is not int or value < 0:
                raise ValueError("nonnegative integer counters required")
            key = (item["source"], item["id"], item["metric"])
            if key in unique and unique[key] != item:
                raise ValueError("conflicting observation")
            unique[key] = dict(item)
        result_dict = dict(
            outcome=outcome,
            duration_ms=duration_ms,
            cost=None,
            provider_request_count=None,
            observations=[unique[key] for key in sorted(unique)],
        )
        if route is not None:
            if not isinstance(route, dict):
                raise ValueError("route must be a dict")
            _assert_no_credentials(route)
            for key in ("logical_call_id", "requested_config", "applied_config", "failover_attempts"):
                if key in route and route[key] is not None:
                    result_dict[key] = route[key]
        payload = encoded(result_dict)
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT result FROM call_records WHERE id=?", (call_id,)).fetchone()
            if row is None:
                raise ValueError("unknown call")
            if row[0] is not None and row[0] != payload:
                raise ValueError("conflicting terminal result")
            db.execute("UPDATE call_records SET result=? WHERE id=?", (payload, call_id))
        return self.get(call_id)

    def review(self, call_id, verdict, evidence_digest):
        if verdict not in {"accepted", "rejected", "inconclusive"} or not isinstance(evidence_digest, str) or not re.fullmatch("[0-9a-f]{64}", evidence_digest):
            raise ValueError("independent verdict and evidence digest required")
        payload = encoded(dict(verdict=verdict, evidence_digest=evidence_digest))
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT result,review FROM call_records WHERE id=?", (call_id,)).fetchone()
            if row is None or row[0] is None:
                raise ValueError("execution result required before review")
            if row[1] is not None and row[1] != payload:
                raise ValueError("review is immutable")
            db.execute("UPDATE call_records SET review=? WHERE id=?", (payload, call_id))
        return self.get(call_id)

    def get(self, call_id):
        with self.exchange.connect() as db:
            row = db.execute("SELECT * FROM call_records WHERE id=?", (call_id,)).fetchone()
        if row is None:
            raise ValueError("unknown call")
        return self._decode_row(row)

    @staticmethod
    def _decode_row(row):
        item = dict(row)
        for field in ("metadata", "result", "review"):
            item[field] = json.loads(item[field]) if item[field] else None
        return item

    def calls_between(self, start, end):
        # Native imports retain their original UTC offset. Bound the index by calendar
        # dates first, then compare instants so old records and midnight agree.
        lower = start.astimezone(timezone.utc).date() - timedelta(days=1)
        upper = end.astimezone(timezone.utc).date() + timedelta(days=2)
        with self.exchange.connect() as db:
            rows = db.execute("SELECT * FROM call_records WHERE recorded_at >= ? AND recorded_at < ?",
                              (lower.isoformat(), upper.isoformat()))
            return [self._decode_row(row) for row in rows
                    if start <= datetime.fromisoformat(row["recorded_at"]).astimezone(timezone.utc) < end]

    def export(self):
        with self.exchange.connect() as db:
            calls = [self._decode_row(row) for row in db.execute("SELECT * FROM call_records ORDER BY id")]
        return dict(schema=1, project=str(self.exchange.project), granularity="client_invocation",
                    coverage="instrumented entries only; no full-host coverage claim",
                    calls=calls)

    def page(self, limit=50, offset=0):
        """Bounded newest-first snapshot, with total from the same read transaction."""
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 1000000:
            raise ValueError("invalid page")
        with self.exchange.connect() as db:
            db.execute("BEGIN")
            total = db.execute("SELECT COUNT(*) FROM call_records").fetchone()[0]
            rows = db.execute("""SELECT c.*, t.task_id AS linked_task FROM call_records c
                LEFT JOIN agy_turn_calls l ON l.call_id=c.id LEFT JOIN agy_turns t ON t.id=l.turn_id
                ORDER BY c.recorded_at DESC,c.id DESC LIMIT ? OFFSET ?""",
                              (limit, offset)).fetchall()
        calls = []
        for row in rows:
            item = dict(row)
            for field in ("metadata", "result", "review"):
                item[field] = json.loads(item[field]) if item[field] else None
            calls.append(item)
        return dict(schema=1, project=str(self.exchange.project), granularity="client_invocation",
                    coverage="instrumented entries only", total=total, limit=limit, offset=offset, calls=calls)


def comparison_key(record, *, usage=False):
    """Unknown controls cannot form a controlled A/B cohort. No winner inference."""
    metadata = record["metadata"]
    if record.get("result") is None or any(not metadata.get(k) for k in CONTROLS):
        return None
    key = tuple(metadata[k] for k in CONTROLS)
    if usage:
        if not metadata.get("version"):
            return None
        return key + (metadata["usage_profile"], metadata["model"], metadata["version"])
    return key


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from usage_import import require_output
    parser = argparse.ArgumentParser(description="Export project call metadata, never transcripts")
    parser.add_argument("--project", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    destination = Path(require_output(args.output))
    if destination.exists():
        parser.error("output must be a new file")
    dataset = CallLedger(args.project).export()
    with destination.open("x", encoding="utf-8") as target:
        target.write(json.dumps(dataset, ensure_ascii=False, indent=2, allow_nan=False))
    print(json.dumps({"calls": len(dataset["calls"]), "exported": True}))
