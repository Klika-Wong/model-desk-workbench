"""Multi-brain task lease assignment, cross-review state machine, and user conflict resolution.

Backed by the project's `.workbench-connector/exchange.sqlite3` database via Exchange.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import uuid

from project_connector import ConnectorError, Exchange, text

__all__ = [
    "BridgeError",
    "Step",
    "run_local_step",
    "assign_brains",
    "record_brain_verdict",
    "resolve_user_verdict",
    "list_leases",
]


class BridgeError(ValueError):
    """Raised when multi-brain lease or review invariants are violated."""


def _ensure_table(exchange: Exchange) -> None:
    with exchange.connect() as db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS brain_leases (
                task_id TEXT PRIMARY KEY,
                mode TEXT NOT NULL,
                primary_brain TEXT NOT NULL,
                reviewer_brain TEXT,
                lease_token TEXT NOT NULL,
                verdict_a TEXT,
                verdict_b TEXT,
                user_verdict TEXT,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )


def _validate_brain(obj, label: str) -> dict:
    if not isinstance(obj, dict):
        raise BridgeError(f"{label} must be a dict")
    bid = text(obj.get("id"), 100).strip()
    host = text(obj.get("host"), 60).strip()
    model = text(obj.get("model"), 200).strip()
    effort = text(obj.get("effort", "default"), 32).strip()
    return {"id": bid, "host": host, "model": model, "effort": effort}


def _decode_row(row) -> dict:
    item = dict(row)
    for key in ("primary_brain", "reviewer_brain", "verdict_a", "verdict_b", "user_verdict"):
        item[key] = json.loads(item[key]) if item.get(key) else None
    return item


def _read_lease(db, task_id):
    row = db.execute("SELECT * FROM brain_leases WHERE task_id=?", (task_id,)).fetchone()
    if row is None:
        raise BridgeError("lease not found for task")
    return _decode_row(row)


def get_lease(project, task_id: str) -> dict:
    ex = Exchange(project)
    _ensure_table(ex)
    with ex.connect() as db:
        return _read_lease(db, task_id)


def assign_brains(project, task_id: str, primary_brain: dict, reviewer_brain: dict | None = None) -> dict:
    ex = Exchange(project)
    ex.get(task_id)  # Verify task exists in bound project
    _ensure_table(ex)

    pb = _validate_brain(primary_brain, "primary_brain")
    rb = _validate_brain(reviewer_brain, "reviewer_brain") if reviewer_brain is not None else None
    if rb is not None and rb["id"] == pb["id"]:
        raise BridgeError("primary_brain and reviewer_brain must have distinct IDs")

    mode = "dual" if rb is not None else "single"
    now = datetime.now(timezone.utc).isoformat()
    lease_token = uuid.uuid4().hex

    with ex.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute(
            """INSERT INTO brain_leases
               (task_id, mode, primary_brain, reviewer_brain, lease_token,
                verdict_a, verdict_b, user_verdict, status, updated_at)
               VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 'leased', ?)
               ON CONFLICT(task_id) DO UPDATE SET
                 mode=excluded.mode,
                 primary_brain=excluded.primary_brain,
                 reviewer_brain=excluded.reviewer_brain,
                 lease_token=excluded.lease_token,
                 verdict_a=NULL,
                 verdict_b=NULL,
                 user_verdict=NULL,
                 status='leased',
                 updated_at=excluded.updated_at
               WHERE brain_leases.status NOT IN ('accepted', 'blocked', 'awaiting_user_verdict')""",
            (
                task_id,
                mode,
                json.dumps(pb, ensure_ascii=False),
                json.dumps(rb, ensure_ascii=False) if rb else None,
                lease_token,
                now,
            ),
        )
        if cur.rowcount != 1:
            raise BridgeError("cannot overwrite finalized or conflict-pending lease")
    return get_lease(project, task_id)


def record_brain_verdict(project, task_id: str, brain_id: str, verdict: str, evidence: str) -> dict:
    if verdict not in ("accepted", "blocked"):
        raise BridgeError("verdict must be accepted or blocked")
    text(brain_id, 100)
    text(evidence, 8000)

    ex = Exchange(project)
    text(task_id, 64)
    _ensure_table(ex)
    with ex.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        task = db.execute("SELECT worker FROM tasks WHERE id=?", (task_id,)).fetchone()
        if task is None:
            raise ConnectorError("unknown task")
        if task["worker"] == brain_id.strip():
            raise BridgeError("worker cannot review its own task output")
        lease = _read_lease(db, task_id)
        if lease["status"] in ("accepted", "blocked", "awaiting_user_verdict"):
            raise BridgeError("lease review is already locked; conflict or terminal verdict cannot be overwritten")

        bid = brain_id.strip()
        pb_id = lease["primary_brain"]["id"]
        rb_id = lease["reviewer_brain"]["id"] if lease["reviewer_brain"] else None
        if bid not in {pb_id, rb_id}:
            raise BridgeError("brain_id is not assigned to this task")

        now = datetime.now(timezone.utc).isoformat()
        entry = {"brain_id": bid, "verdict": verdict, "evidence": evidence, "at": now}

        verdict_a = lease["verdict_a"]
        verdict_b = lease["verdict_b"]
        if bid == pb_id:
            if verdict_a is not None:
                raise BridgeError("primary_brain already recorded a verdict")
            verdict_a = entry
        else:
            if verdict_b is not None:
                raise BridgeError("reviewer_brain already recorded a verdict")
            verdict_b = entry

        if lease["mode"] == "single":
            new_status = verdict_a["verdict"]
        else:
            if verdict_a is not None and verdict_b is not None:
                if verdict_a["verdict"] == verdict_b["verdict"]:
                    new_status = verdict_a["verdict"]
                else:
                    new_status = "awaiting_user_verdict"
            else:
                new_status = "partial_review"

        db.execute(
            """UPDATE brain_leases
               SET verdict_a=?, verdict_b=?, status=?, updated_at=?
               WHERE task_id=?""",
            (
                json.dumps(verdict_a, ensure_ascii=False) if verdict_a else None,
                json.dumps(verdict_b, ensure_ascii=False) if verdict_b else None,
                new_status,
                now,
                task_id,
            ),
        )
        return _read_lease(db, task_id)


def resolve_user_verdict(project, task_id: str, verdict: str, note: str) -> dict:
    if verdict not in ("accepted", "blocked"):
        raise BridgeError("user verdict must be accepted or blocked")
    text(note, 4000)
    ex = Exchange(project)
    lease = get_lease(project, task_id)
    if lease["status"] != "awaiting_user_verdict":
        raise BridgeError("task is not awaiting_user_verdict")

    now = datetime.now(timezone.utc).isoformat()
    uv = {"verdict": verdict, "note": note, "at": now}
    with ex.connect() as db:
        changed = db.execute(
            """UPDATE brain_leases
               SET user_verdict=?, status=?, updated_at=?
               WHERE task_id=? AND status='awaiting_user_verdict'""",
            (json.dumps(uv, ensure_ascii=False), verdict, now, task_id),
        ).rowcount
        if changed != 1:
            raise BridgeError("conflict state changed")
    return get_lease(project, task_id)


def list_leases(project) -> list[dict]:
    ex = Exchange(project)
    _ensure_table(ex)
    with ex.connect() as db:
        rows = db.execute("SELECT * FROM brain_leases ORDER BY updated_at DESC LIMIT 100").fetchall()
    return [_decode_row(r) for r in rows]


@dataclass(frozen=True)
class Step:
    step_id: str
    kind: str
    goal: str
    inputs: tuple[str, ...]
    output: str
    acceptance: str
    permission: str
    depends_on: tuple[str, ...] = ()

    def __post_init__(self):
        for value in (self.step_id, self.kind, self.goal, self.output, self.acceptance, self.permission):
            text(value, 200)
        for refs in (self.inputs, self.depends_on):
            if type(refs) is not tuple or len(refs) > 30:
                raise BridgeError("bounded immutable references required")
            for value in refs:
                text(value, 200)
        if not self.inputs or self.step_id in self.depends_on:
            raise BridgeError("invalid step dependency or input")


def run_local_step(project, task_id, claim, step, *, approved):
    """Call one explicitly registered, argument-free local program at most once.

    The trusted host binds each (project, task, exact step) to a closure with
    its own scoped inputs. No user-provided command text is interpreted here.
    """
    from dispatch_policy import step_route
    from evidence import build_manifest

    if not isinstance(step, Step) or step_route(step.kind) != "local":
        raise BridgeError("not a deterministic local operation")
    ex = Exchange(project)
    program = approved.get((ex.project, task_id, step))
    if not callable(program):
        raise BridgeError("local program not approved for this step")
    key = (task_id, step.step_id)
    with ex.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS local_steps (
            task_id TEXT NOT NULL, step_id TEXT NOT NULL, specification TEXT NOT NULL,
            status TEXT NOT NULL, output_digest TEXT, PRIMARY KEY(task_id,step_id))""")
        task = db.execute("SELECT body FROM tasks WHERE id=? AND state='running' AND claim=?",
                          (task_id, claim)).fetchone()
        if not task or not set(step.inputs) <= set(json.loads(task["body"])["files"]):
            raise BridgeError("active claim and authorized inputs required")
        for name in step.depends_on:
            if not db.execute("SELECT 1 FROM local_steps WHERE task_id=? AND step_id=? AND status='succeeded'",
                              (task_id, name)).fetchone():
                raise BridgeError("local dependency did not succeed")
        if db.execute("SELECT 1 FROM local_steps WHERE task_id=? AND step_id=?", key).fetchone():
            raise BridgeError("already reserved, review existing evidence before further work")
        build_manifest(ex.project, list(step.inputs))
        db.execute("INSERT INTO local_steps VALUES(?,?,?,'running',NULL)",
                   (*key, json.dumps(asdict(step), ensure_ascii=False)))
    # Commit the reservation before calling any program. A crash leaves an
    # outstanding reservation. A following process may never auto-replay it.
    status, digest = "unknown", None
    try:
        result = program()
        if isinstance(result, dict) and type(result.get("ok")) is bool:
            payload = json.dumps(result.get("evidence"), allow_nan=False, sort_keys=True).encode()
            digest = hashlib.sha256(payload).hexdigest()
            if not result["ok"]:
                status = "failed"
            elif result.get("evidence") is not None:
                status = "succeeded"
        return dict(task_id=task_id, step_id=step.step_id, status=status,
                    output_digest=digest, evidence=result.get("evidence") if status == "succeeded" else None)
    finally:
        with ex.connect() as db:
            db.execute("UPDATE local_steps SET status=?,output_digest=? WHERE task_id=? AND step_id=?",
                       (status, digest, *key))
