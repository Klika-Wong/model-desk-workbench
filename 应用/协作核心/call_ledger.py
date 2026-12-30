"""Project-local call metadata for future controlled comparisons; no transcripts.

Native counters remain observations, never a universal token total. Runtime
records live in the existing project connector DB, outside Model Desk records.
"""
import hashlib
import json
import math
import re
import uuid
from datetime import datetime, timedelta, timezone

from project_connector import Exchange
from pricing_catalog import METERS, accounting, checked_charges, instant

METRICS = {"input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens",
           "cache_write_tokens", "duration_ms", "requests"}
CONTROLS = ("task_digest", "prompt_digest", "rubric_digest", "environment_digest")
REQUIRED = {"task_id", "phase", "attempt", "agent", "model", "usage_profile"}
OPTIONAL = set(CONTROLS) | {"session_load", "billing_plan", "configuration_digest", "task_kind", "difficulty", "executor", "version", "thinking", "experiment_id", "arm", "account_alias", "record_origin"}


def undispatched(result):
    """Only a final V6 zero-request receipt releases a reservation. Pending calls still count."""
    requests = [o for o in (result or {}).get("observations", ())
                if o.get("metric") == "requests" and o.get("source") == "v6-executor"]
    return bool(requests) and all(o.get("quality") == "actual" and o.get("value") == 0 for o in requests)


def apply_usage_corrections(result, extra, baseline):
    if extra:
        counters = json.loads(extra)
        for obs in result["observations"]:
            if obs["source"]=="workbuddy-native" and obs["metric"] in counters:
                obs.update(value=counters[obs["metric"]],quality="actual")
    if baseline:
        counters = json.loads(baseline)
        for obs in result["observations"]:
            if obs["source"] == "codex-native" and obs["metric"] in counters:
                obs["value"] -= counters[obs["metric"]]
    return result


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
    def __init__(self, project, *, catalog=None):
        self.catalog = catalog
        self.exchange = Exchange(project)
        with self.exchange.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS call_records (
                id TEXT PRIMARY KEY, metadata TEXT NOT NULL, recorded_at TEXT NOT NULL,
                result TEXT, review TEXT)""")
            db.execute("CREATE TABLE IF NOT EXISTS history_pruned_calls(id TEXT PRIMARY KEY)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS history_skip_expired_native BEFORE INSERT ON call_records
                WHEN json_extract(new.metadata,'$.record_origin') GLOB '*-native-jsonl'
                AND EXISTS (SELECT 1 FROM history_pruned_calls WHERE id=new.id)
                BEGIN SELECT raise(IGNORE); END""")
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

            db.execute("""CREATE TABLE IF NOT EXISTS codex_resume_baselines (
                call_id TEXT PRIMARY KEY REFERENCES call_records(id), counters TEXT NOT NULL)""")
            db.execute("""CREATE VIEW IF NOT EXISTS measured_calls AS
                SELECT c.*, b.counters AS resume_baseline FROM call_records c
                LEFT JOIN codex_resume_baselines b ON b.call_id=c.id""")

            db.execute("""CREATE TABLE IF NOT EXISTS native_usage_supplements (
                call_id TEXT PRIMARY KEY REFERENCES call_records(id), usage TEXT NOT NULL)""")
            db.execute("""CREATE VIEW IF NOT EXISTS dialogue_measured_calls AS
                SELECT m.*, n.usage AS additional_native_usage FROM measured_calls m
                LEFT JOIN native_usage_supplements n ON n.call_id=m.id""")

            # Each Exchange DB belongs to exactly one project. Aggregate snapshots
            # must never inflate physical call or provider bill counts.
            db.execute("""CREATE TABLE IF NOT EXISTS handoff_receipts (
                kind TEXT, run TEXT, revision INTEGER, agent TEXT, payload TEXT NOT NULL,
                PRIMARY KEY(kind,run,revision,agent))""")

    def import_handoff(self, report, *, revision=None):
        from handoff_usage import ingest
        return ingest(self, report, revision=revision)

    def handoff_receipts(self, run):
        """Latest complete snapshot plus per-turn metadata, never cumulative sums of snapshots."""
        with self.exchange.connect() as db:
            db.execute("BEGIN")
            latest = db.execute("SELECT MAX(revision) FROM handoff_receipts WHERE kind='usage' AND run=?",
                                (run,)).fetchone()[0]
            usage = {agent: json.loads(payload) for agent, payload in db.execute(
                "SELECT agent,payload FROM handoff_receipts WHERE kind='usage' AND run=? AND revision=?",
                (run, latest))}
            turns = [dict(json.loads(payload), revision=rev, actor=agent) for rev, agent, payload in db.execute(
                "SELECT revision,agent,payload FROM handoff_receipts WHERE kind='turn' AND run=? ORDER BY revision,agent",
                (run,))]
        return dict(revision=latest, task_totals=usage.pop("", None), peers=usage, turns=turns)

    def record_workbuddy_usage(self, call_id, counters):
        """Fill previously unknown native counts while retaining the original call record."""
        fields = {"input_tokens","output_tokens","cache_read_tokens","cache_write_tokens","reasoning_tokens"}
        if not counters or not set(counters) <= fields or any(type(n) is not int or n < 0 for n in counters.values()):
            raise ValueError("Invalid native token counts")
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT metadata,result FROM call_records WHERE id=?", (call_id,)).fetchone()
            meta = json.loads(row["metadata"]) if row else {}
            if not call_id.startswith("dialog-") or meta.get("agent")!="workbuddy":
                raise ValueError("Expected a WorkBuddy dialogue receipt")
            result = json.loads(row["result"] or "{}")
            unknown = {obs["metric"] for obs in result.get("observations",[])
                       if obs["source"]=="workbuddy-native" and obs["quality"]=="unknown"}
            if result.get("outcome") != "completed" or not set(counters) <= unknown:
                raise ValueError("Existing measurements differ")
            data=encoded(counters)
            db.execute("INSERT OR IGNORE INTO native_usage_supplements VALUES(?,?)",(call_id,data))
            if db.execute("SELECT usage FROM native_usage_supplements WHERE call_id=?",(call_id,)).fetchone()[0]!=data:
                raise ValueError("Conflicting native receipt")

    def record_dialogue_cache_write(self, call_id, host, value):
        """Supplement a retained receipt without changing its recorded native result."""
        if host not in {"claude", "opencode"} or not call_id.startswith("dialog-") or type(value) is not int or value < 0:
            raise ValueError("Invalid native cache write count")
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT metadata,result FROM call_records WHERE id=?", (call_id,)).fetchone()
            if not row:
                return False
            meta, result = json.loads(row["metadata"]), json.loads(row["result"] or "{}")
            if meta.get("agent") != host or meta.get("usage_profile") != "v6-native-stream" or result.get("outcome") != "completed":
                raise ValueError("Expected a completed native dialogue receipt")
            for obs in result.get("observations", []):
                if obs.get("metric") == "cache_write_tokens" and obs.get("quality") == "actual":
                    if obs.get("value") != value:
                        raise ValueError("Conflicting original cache write count")
                    return False
            previous = db.execute("SELECT usage FROM native_usage_supplements WHERE call_id=?", (call_id,)).fetchone()
            supplement = json.loads(previous[0]) if previous else {}
            if "cache_write_tokens" in supplement:
                if supplement["cache_write_tokens"] != value:
                    raise ValueError("Conflicting supplemented cache write count")
                return False
            supplement["cache_write_tokens"] = value
            db.execute("INSERT OR REPLACE INTO native_usage_supplements(call_id,usage) VALUES(?,?)",
                       (call_id, encoded(supplement)))
            return True

    def record_codex_resume_baseline(self, call_id, total, baseline):
        """Attach audited native counters to a legacy cumulative receipt without modifying its result."""
        fields = {"input_tokens", "output_tokens", "reasoning_tokens", "cache_read_tokens"}
        if set(total) != fields or set(baseline) != fields or any(
                type(baseline[k]) is not int or type(total[k]) is not int or not 0 <= baseline[k] <= total[k] for k in fields):
            raise ValueError("Invalid native usage baseline")
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT metadata,result FROM call_records WHERE id=?", (call_id,)).fetchone()
            meta = json.loads(row["metadata"]) if row else {}
            if not call_id.startswith("dialog-") or meta.get("agent") != "codex" or meta.get("usage_profile") != "v6-native-stream":
                raise ValueError("Expected a native Codex dialogue")
            result = json.loads(row["result"] or "{}")
            actual = {o["metric"]: o["value"] for o in result.get("observations", [])
                      if o["source"] == "codex-native" and o["quality"] == "actual"}
            if result.get("outcome") != "completed" or actual != total:
                raise ValueError("Raw invocation counters differ from native evidence")
            payload = encoded(baseline)
            db.execute("INSERT OR IGNORE INTO codex_resume_baselines VALUES(?,?)", (call_id,payload))
            if db.execute("SELECT counters FROM codex_resume_baselines WHERE call_id=?", (call_id,)).fetchone()[0] != payload:
                raise ValueError("Conflicting native usage baseline")

    def reserve_agy_turn(self, task_id, session, model):
        turn = uuid.uuid4().hex
        with self.exchange.connect() as db:
            if not db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise ValueError("当前项目找不到该协作任务")
            db.execute("INSERT INTO agy_turns VALUES(?,?,?,?,?)",
                       (turn, task_id, session, model, datetime.now(timezone.utc).isoformat()))
        return turn

    def begin(self, call_id, metadata, *, recorded_at=None):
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
        stamp = instant(recorded_at) if recorded_at is not None else datetime.now(timezone.utc).isoformat()
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT metadata,recorded_at FROM call_records WHERE id=?", (call_id,)).fetchone()
            if old:
                previous = json.loads(old["metadata"])
                previous.pop("price_version", None)
                # Physical receipts may arrive first through an export without phase.
                # Refine only after the terminal payload is also known to match.
                if (call_id.startswith("receipt-") and metadata.get("record_origin") == "native-receipt"
                        and "unknown" in (previous.get("phase"), metadata["phase"])):
                    previous["phase"] = metadata["phase"]
                if previous != metadata or (recorded_at is not None and old["recorded_at"] != stamp):
                    raise ValueError("conflicting call identity")
            else:
                saved = dict(metadata)
                if metadata.get("billing_plan"):
                    saved["price_version"] = self.catalog.snapshot(
                        metadata["agent"], metadata["model"], metadata["billing_plan"], stamp
                    ) if self.catalog else None
                elif metadata.get("record_origin") in ("single_run", "instrumented"):
                    from benefits.costs import pinned
                    price = pinned(self.exchange.project, metadata["agent"], metadata["model"], stamp)
                    if price:
                        saved["price_version"] = price
                db.execute("INSERT INTO call_records(id,metadata,recorded_at) VALUES (?,?,?)",
                           (call_id, encoded(saved), stamp))
        return self.get(call_id)

    def import_native(self, native_id, metadata, recorded_at, counts, *, outcome="completed", charges=None, session_id=None):
        """Use a physical provider request identity independent of its export channel."""
        if not isinstance(native_id, str) or not native_id.strip() or len(native_id) > 4096:
            raise ValueError("invalid native identity")
        if session_id is not None:
            identifier(session_id)
        if set(counts) - set(METERS):
            raise ValueError("unexpected native counter")
        key = [metadata["agent"], metadata.get("account_alias"), native_id]
        if session_id is not None:
            key.append(session_id)  # Only IDs local to a particular session use this namespace.
        call_id = "receipt-" + hashlib.sha256(encoded(key).encode()).hexdigest()
        observations = []
        for metric in METERS:
            value = counts.get(metric)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("invalid native counter")
            observations.append(dict(id=call_id, metric=metric, value=value,
                                     quality="unknown" if value is None else "actual",
                                     source="provider-native"))
        if outcome not in {"completed", "failed", "interrupted"}:
            raise ValueError("invalid execution outcome")
        if charges is not None:
            checked_charges(charges)
        self.begin(call_id, dict(metadata, record_origin="native-receipt"), recorded_at=recorded_at)
        return self.finish(call_id, outcome, None, observations, charges=charges, _phase=metadata["phase"])

    def finish(self, call_id, outcome, duration_ms, observations, *, route=None, charges=None, _phase=None):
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
        if charges is not None:
            result_dict["charges"] = checked_charges(charges)
        if route is not None:
            if not isinstance(route, dict):
                raise ValueError("route must be a dict")
            _assert_no_credentials(route)
            for key in ("logical_call_id", "requested_config", "applied_config", "failover_attempts", "plan_receipt"):
                if key in route and route[key] is not None:
                    result_dict[key] = route[key]
        payload = encoded(result_dict)
        with self.exchange.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT result,metadata FROM call_records WHERE id=?", (call_id,)).fetchone()
            if row is None:
                raise ValueError("unknown call")
            if row[0] is not None and row[0] != payload:
                raise ValueError("conflicting terminal result")
            if _phase not in (None, "unknown"):
                meta = json.loads(row["metadata"])
                if (meta.get("record_origin") != "native-receipt" or not call_id.startswith("receipt-")
                        or _phase not in {"plan", "implement", "review", "repair", "calibration"}
                        or meta["phase"] not in ("unknown", _phase)):
                    raise ValueError("conflicting call identity")
                if meta["phase"] == "unknown":
                    meta["phase"] = _phase
                    db.execute("UPDATE call_records SET metadata=? WHERE id=?", (encoded(meta), call_id))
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
            row = db.execute("SELECT * FROM dialogue_measured_calls WHERE id=?", (call_id,)).fetchone()
        if row is None:
            raise ValueError("unknown call")
        return self._decode_row(row)

    @staticmethod
    def _decode_row(row):
        item = dict(row)
        for field in ("metadata", "result", "review"):
            item[field] = json.loads(item[field]) if item[field] else None
        apply_usage_corrections(item["result"], item.pop("additional_native_usage", None),
                                item.pop("resume_baseline", None))
        if item["result"] and ("price_version" in item["metadata"] or "charges" in item["result"]):
            item["result"]["accounting"] = accounting(item["metadata"], item["result"])
        return item

    def calls_between(self, start, end):
        # Native imports retain their original UTC offset. Bound the index by calendar
        # dates first, then compare instants so old records and midnight agree.
        lower = start.astimezone(timezone.utc).date() - timedelta(days=1)
        upper = end.astimezone(timezone.utc).date() + timedelta(days=2)
        with self.exchange.connect() as db:
            rows = db.execute("SELECT * FROM dialogue_measured_calls WHERE recorded_at >= ? AND recorded_at < ?",
                              (lower.isoformat(), upper.isoformat()))
            return [self._decode_row(row) for row in rows
                    if start <= datetime.fromisoformat(row["recorded_at"]).astimezone(timezone.utc) < end]

    def export(self):
        with self.exchange.connect() as db:
            calls = [self._decode_row(row) for row in db.execute("SELECT * FROM dialogue_measured_calls ORDER BY id")]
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
            rows = db.execute("""SELECT c.*, t.task_id AS linked_task FROM dialogue_measured_calls c
                LEFT JOIN agy_turn_calls l ON l.call_id=c.id LEFT JOIN agy_turns t ON t.id=l.turn_id
                ORDER BY c.recorded_at DESC,c.id DESC LIMIT ? OFFSET ?""",
                              (limit, offset)).fetchall()
        calls = [self._decode_row(row) for row in rows]
        return dict(schema=1, project=str(self.exchange.project), granularity="client_invocation",
                    coverage="instrumented entries only", total=total, limit=limit, offset=offset, calls=calls)


def executed_candidates(attempts):
    if not isinstance(attempts, list):
        return []
    return [a for a in attempts if isinstance(a, dict) and a.get("outcome") != "blocked"
            and all(isinstance(a.get(k), str) and a[k] for k in ("host", "model"))]


def comparison_key(record, *, usage=False):
    """Unknown controls cannot form a controlled A/B cohort. No winner inference."""
    metadata = record["metadata"]
    if record.get("result") is None or any(not metadata.get(k) for k in CONTROLS):
        return None
    key = tuple(metadata[k] for k in CONTROLS)
    if usage:
        attempts = executed_candidates(record["result"].get("failover_attempts"))
        if metadata.get("record_origin") == "single_run" and any(
            (a["host"], a["model"]) != (metadata["agent"], metadata["model"]) for a in attempts
        ):
            return None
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
