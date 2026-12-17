"""Multi-stage automatic continuation controller with hashed handoff & atomic dispatch.

Implements the five core invariants required by the workbench handoff specification:
1. Upstream acceptance gate: downstream stays `waiting` until upstream is `accepted`.
2. Hashed handoff integrity & staleness: missing/mismatched/stale artifacts keep downstream `waiting` and reject dispatch.
3. Atomic single-winner concurrent dispatch: SQLite `BEGIN IMMEDIATE` ensures at most one request acquires dispatch rights.
4. Irreversible cancellation terminal state: `cancelled` can never be resurrected by sync, recovery, or re-queue.
5. Restart recovery without silent re-dispatch: unknown `in_flight` runs become `pending_recovery` until explicitly reconciled.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid


class StageWorkflowError(ValueError):
    """Raised when stage workflow invariants are violated."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class StageController:
    """SQLite-backed multi-stage continuation controller bound to a single project root."""

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).resolve(strict=True)
        self.db_dir = self.project_root / ".workbench-connector"
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.db_dir / "stage_workflow.sqlite3"
        self._init_db()
        from stage_executors import recover_stage_context
        recover_stage_context(self.project_root)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS goals (
                    goal_id TEXT PRIMARY KEY,
                    project_root TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stages (
                    goal_id TEXT NOT NULL,
                    stage_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    depends_on TEXT,
                    executor TEXT NOT NULL,
                    model TEXT NOT NULL,
                    effort TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    expected_artifacts_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    active_dispatch_id TEXT,
                    handoff_json TEXT,
                    handoff_sha256 TEXT,
                    reviewer TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (goal_id, stage_id),
                    FOREIGN KEY (goal_id) REFERENCES goals(goal_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS dispatches (
                    dispatch_id TEXT PRIMARY KEY,
                    goal_id TEXT NOT NULL,
                    stage_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    executor TEXT NOT NULL,
                    model TEXT NOT NULL,
                    effort TEXT NOT NULL,
                    status TEXT NOT NULL,
                    output TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    usage_json TEXT,
                    created_at TEXT NOT NULL,
                    finished_at TEXT,
                    FOREIGN KEY (goal_id, stage_id) REFERENCES stages(goal_id, stage_id) ON DELETE CASCADE
                );
                """
            )
        finally:
            conn.close()

    def _resolve_artifact(self, rel_or_abs: str | Path) -> tuple[str, Path]:
        raw_path = Path(rel_or_abs)
        candidate = raw_path if raw_path.is_absolute() else (self.project_root / raw_path)
        if candidate.is_symlink():
            raise StageWorkflowError(f"artifact cannot be a symlink: {rel_or_abs}")
        resolved = candidate.resolve(strict=False)
        try:
            rel = resolved.relative_to(self.project_root)
        except ValueError:
            raise StageWorkflowError(f"artifact escapes project root: {rel_or_abs}") from None
        # Check no parent component inside project is a symlink
        cur = self.project_root
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                raise StageWorkflowError(f"artifact path traverses symlink: {rel_or_abs}")
        if not resolved.exists() or not resolved.is_file():
            raise StageWorkflowError(f"artifact does not exist: {rel.as_posix()}")
        return rel.as_posix(), resolved

    def compute_handoff(self, goal_id: str, stage_id: str, artifact_paths: list[str]) -> dict:
        if not artifact_paths:
            raise StageWorkflowError("at least one artifact path is required for handoff")
        artifacts: list[dict] = []
        seen: set[str] = set()
        for path in artifact_paths:
            rel_posix, resolved = self._resolve_artifact(path)
            if rel_posix in seen:
                continue
            seen.add(rel_posix)
            raw = resolved.read_bytes()
            artifacts.append(
                {
                    "path": rel_posix,
                    "sha256": _sha256_bytes(raw),
                    "bytes": len(raw),
                }
            )
        artifacts.sort(key=lambda item: item["path"])
        body = {
            "schema": 1,
            "project": str(self.project_root),
            "goal_id": goal_id,
            "stage_id": stage_id,
            "artifacts": artifacts,
        }
        digest = _sha256_bytes(_canonical_json(body).encode("utf-8"))
        return {**body, "handoff_sha256": digest}

    def verify_handoff(self, handoff: dict | None, expected_goal_id: str, expected_stage_id: str) -> tuple[bool, str]:
        if not isinstance(handoff, dict):
            return False, "handoff missing"
        if handoff.get("project") != str(self.project_root):
            return False, "handoff project mismatch"
        if handoff.get("goal_id") != expected_goal_id or handoff.get("stage_id") != expected_stage_id:
            return False, "handoff goal or stage mismatch"
        artifacts = handoff.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            return False, "handoff artifacts missing"
        recorded_digest = handoff.get("handoff_sha256")
        body = {
            "schema": handoff.get("schema", 1),
            "project": handoff["project"],
            "goal_id": handoff["goal_id"],
            "stage_id": handoff["stage_id"],
            "artifacts": artifacts,
        }
        expected_digest = _sha256_bytes(_canonical_json(body).encode("utf-8"))
        if recorded_digest != expected_digest:
            return False, "handoff digest mismatch"
        for item in artifacts:
            rel_path = item.get("path")
            recorded_sha = item.get("sha256")
            if not isinstance(rel_path, str) or not isinstance(recorded_sha, str):
                return False, "malformed artifact entry"
            try:
                _, resolved = self._resolve_artifact(rel_path)
            except StageWorkflowError as exc:
                return False, f"artifact unavailable: {exc}"
            current_sha = _sha256_bytes(resolved.read_bytes())
            if current_sha != recorded_sha:
                return False, f"stale artifact modified on disk: {rel_path}"
        return True, "ok"

    def create_goal(self, goal_id: str, title: str, stages: list[dict]) -> dict:
        if not goal_id or not title or not stages:
            raise StageWorkflowError("goal_id, title, and non-empty stages are required")
        seen_ids: set[str] = set()
        for st in stages:
            sid = str(st.get("stage_id", "")).strip()
            if not sid or sid in seen_ids:
                raise StageWorkflowError(f"invalid or duplicate stage_id: {sid!r}")
            seen_ids.add(sid)
        for st in stages:
            dep = st.get("depends_on")
            if dep is not None and dep not in seen_ids:
                raise StageWorkflowError(f"unknown depends_on stage: {dep!r}")
            if dep == st["stage_id"]:
                raise StageWorkflowError("stage cannot depend on itself")
        dependencies = {str(st["stage_id"]).strip(): st.get("depends_on") for st in stages}
        checked = set()
        for sid in dependencies:
            chain = set()
            while sid is not None and sid not in checked:
                if sid in chain:
                    raise StageWorkflowError(f"cyclic stage dependency: {sid}")
                chain.add(sid)
                sid = dependencies[sid]
            checked.update(chain)

        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute("SELECT 1 FROM goals WHERE goal_id=?", (goal_id,)).fetchone()
            if exists:
                raise StageWorkflowError(f"goal already exists: {goal_id}")
            conn.execute(
                "INSERT INTO goals (goal_id, project_root, title, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (goal_id, str(self.project_root), title, "active", now, now),
            )
            for idx, st in enumerate(stages):
                dep = st.get("depends_on")
                init_state = "ready" if dep is None else "waiting"
                conn.execute(
                    """INSERT INTO stages (
                        goal_id, stage_id, seq, title, depends_on, executor, model, effort,
                        prompt, expected_artifacts_json, state, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        goal_id,
                        st["stage_id"],
                        idx,
                        st.get("title", st["stage_id"]),
                        dep,
                        st["executor"],
                        st["model"],
                        st.get("effort", "medium"),
                        st.get("prompt", ""),
                        json.dumps(list(st.get("expected_artifacts", [])), ensure_ascii=False),
                        init_state,
                        now,
                    ),
                )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return self.get_goal(goal_id)

    def _decode_stage(self, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["expected_artifacts"] = json.loads(item.pop("expected_artifacts_json") or "[]")
        item["handoff"] = json.loads(item.pop("handoff_json")) if item.get("handoff_json") else None
        return item

    def _decode_dispatch(self, row: sqlite3.Row) -> dict:
        item = dict(row)
        item["usage"] = json.loads(item.pop("usage_json")) if item.get("usage_json") else None
        return item

    def get_goal(self, goal_id: str) -> dict:
        conn = self._connect()
        try:
            grow = conn.execute("SELECT * FROM goals WHERE goal_id=?", (goal_id,)).fetchone()
            if not grow:
                raise StageWorkflowError(f"goal not found: {goal_id}")
            srows = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? ORDER BY seq ASC", (goal_id,)
            ).fetchall()
            drows = conn.execute(
                "SELECT * FROM dispatches WHERE goal_id=? ORDER BY created_at ASC", (goal_id,)
            ).fetchall()
            return {
                **dict(grow),
                "stages": [self._decode_stage(r) for r in srows],
                "dispatches": [self._decode_dispatch(r) for r in drows],
            }
        finally:
            conn.close()

    def list_goals(self) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT goal_id FROM goals ORDER BY created_at DESC").fetchall()
            return [self.get_goal(r["goal_id"]) for r in rows]
        finally:
            conn.close()

    def cancel_stage(self, goal_id: str, stage_id: str, reason: str = "") -> dict:
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            if not row:
                raise StageWorkflowError(f"stage not found: {goal_id}/{stage_id}")
            if row["state"] == "accepted":
                raise StageWorkflowError("accepted stages cannot be cancelled")
            conn.execute(
                "UPDATE stages SET state='cancelled', cancel_reason=?, updated_at=? WHERE goal_id=? AND stage_id=?",
                (reason or "cancelled by operator", now, goal_id, stage_id),
            )
            if row["active_dispatch_id"]:
                conn.execute(
                    "UPDATE dispatches SET status='cancelled', finished_at=? WHERE dispatch_id=? AND status='in_flight'",
                    (now, row["active_dispatch_id"]),
                )
            conn.execute("UPDATE goals SET updated_at=? WHERE goal_id=?", (now, goal_id))
            conn.execute("COMMIT")
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            return self._decode_stage(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def acquire_dispatch(self, goal_id: str, stage_id: str, request_id: str) -> dict:
        if not request_id or not str(request_id).strip():
            raise StageWorkflowError("request_id is required")
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            if not row:
                raise StageWorkflowError(f"stage not found: {goal_id}/{stage_id}")
            state = row["state"]
            if state == "cancelled":
                raise StageWorkflowError("stage is cancelled")
            if state == "pending_recovery":
                raise StageWorkflowError("stage is pending_recovery; explicit reconcile required")
            if state in ("in_flight", "submitted", "accepted"):
                conn.execute("COMMIT")
                return {
                    "acquired": False,
                    "reason": "already_claimed",
                    "active_dispatch_id": row["active_dispatch_id"],
                    "stage_state": state,
                }
            dup_req = conn.execute(
                "SELECT dispatch_id, status FROM dispatches WHERE goal_id=? AND stage_id=? AND request_id=?",
                (goal_id, stage_id, request_id),
            ).fetchone()
            if dup_req is not None:
                conn.execute("COMMIT")
                return {
                    "acquired": False,
                    "reason": "duplicate_request_id",
                    "active_dispatch_id": dup_req["dispatch_id"],
                    "stage_state": state,
                }

            upstream_handoff = None
            dep = row["depends_on"]
            if dep is not None:
                up = conn.execute(
                    "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, dep)
                ).fetchone()
                if not up or up["state"] != "accepted":
                    if state != "waiting":
                        conn.execute(
                            "UPDATE stages SET state='waiting', active_dispatch_id=NULL, updated_at=? WHERE goal_id=? AND stage_id=?",
                            (now, goal_id, stage_id),
                        )
                    conn.execute("COMMIT")
                    raise StageWorkflowError(f"upstream stage {dep} is not accepted")
                upstream_handoff = json.loads(up["handoff_json"]) if up["handoff_json"] else None
                ok, reason = self.verify_handoff(upstream_handoff, goal_id, dep)
                if not ok:
                    # Persist waiting state BEFORE raising so rejected stale handoff never leaves stage ready
                    conn.execute(
                        "UPDATE stages SET state='waiting', active_dispatch_id=NULL, updated_at=? WHERE goal_id=? AND stage_id=?",
                        (now, goal_id, stage_id),
                    )
                    conn.execute("COMMIT")
                    raise StageWorkflowError(f"upstream handoff missing or stale: {reason}")

            if state not in ("ready", "failed"):
                conn.execute("COMMIT")
                raise StageWorkflowError(f"stage not dispatchable in state: {state}")

            dispatch_id = f"dsp-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """INSERT INTO dispatches (
                    dispatch_id, goal_id, stage_id, request_id, executor, model, effort, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'in_flight', ?)""",
                (dispatch_id, goal_id, stage_id, request_id, row["executor"], row["model"], row["effort"], now),
            )
            conn.execute(
                "UPDATE stages SET state='in_flight', active_dispatch_id=?, updated_at=? WHERE goal_id=? AND stage_id=?",
                (dispatch_id, now, goal_id, stage_id),
            )
            conn.execute("UPDATE goals SET updated_at=? WHERE goal_id=?", (now, goal_id))
            conn.execute("COMMIT")
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            return {
                "acquired": True,
                "dispatch_id": dispatch_id,
                "stage": self._decode_stage(updated),
                "upstream_handoff": upstream_handoff,
            }
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def complete_dispatch(
        self,
        goal_id: str,
        stage_id: str,
        dispatch_id: str,
        ok: bool,
        output: str = "",
        error: str = "",
        usage: dict | None = None,
    ) -> dict:
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            if not row:
                raise StageWorkflowError(f"stage not found: {goal_id}/{stage_id}")
            if row["state"] == "cancelled":
                conn.execute("COMMIT")
                return self._decode_stage(row)
            drow = conn.execute(
                "SELECT * FROM dispatches WHERE dispatch_id=? AND goal_id=? AND stage_id=?",
                (dispatch_id, goal_id, stage_id),
            ).fetchone()
            if not drow:
                raise StageWorkflowError(f"dispatch not found: {dispatch_id}")
            if row["active_dispatch_id"] != dispatch_id or row["state"] != "in_flight" or drow["status"] != "in_flight":
                raise StageWorkflowError("dispatch is no longer in flight")
            new_dispatch_status = "completed" if ok else "failed"
            new_stage_state = "submitted" if ok else "failed"
            conn.execute(
                """UPDATE dispatches
                   SET status=?, output=?, error=?, usage_json=?, finished_at=?
                   WHERE dispatch_id=?""",
                (
                    new_dispatch_status,
                    output,
                    error,
                    json.dumps(usage, ensure_ascii=False) if usage is not None else None,
                    now,
                    dispatch_id,
                ),
            )
            conn.execute(
                "UPDATE stages SET state=?, updated_at=? WHERE goal_id=? AND stage_id=?",
                (new_stage_state, now, goal_id, stage_id),
            )
            conn.execute("UPDATE goals SET updated_at=? WHERE goal_id=?", (now, goal_id))
            conn.execute("COMMIT")
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            return self._decode_stage(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def accept_stage(
        self,
        goal_id: str,
        stage_id: str,
        reviewer: str,
        artifact_paths: list[str],
        notes: str = "",
    ) -> dict:
        if not reviewer or not str(reviewer).strip():
            raise StageWorkflowError("reviewer is required")
        handoff = self.compute_handoff(goal_id, stage_id, artifact_paths)
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            if not row:
                raise StageWorkflowError(f"stage not found: {goal_id}/{stage_id}")
            if row["state"] == "cancelled":
                raise StageWorkflowError("cannot accept a cancelled stage")
            if row["state"] != "submitted":
                raise StageWorkflowError(f"stage cannot be accepted from state: {row['state']}")
            conn.execute(
                """UPDATE stages
                   SET state='accepted', handoff_json=?, handoff_sha256=?, reviewer=?, notes=?, updated_at=?
                   WHERE goal_id=? AND stage_id=?""",
                (
                    _canonical_json(handoff),
                    handoff["handoff_sha256"],
                    reviewer,
                    notes,
                    now,
                    goal_id,
                    stage_id,
                ),
            )
            # Unlock direct downstream waiting stages (never touch cancelled stages)
            conn.execute(
                """UPDATE stages
                   SET state='ready', updated_at=?
                   WHERE goal_id=? AND depends_on=? AND state='waiting'""",
                (now, goal_id, stage_id),
            )
            remaining = conn.execute(
                "SELECT COUNT(*) AS c FROM stages WHERE goal_id=? AND state NOT IN ('accepted', 'cancelled')",
                (goal_id,),
            ).fetchone()["c"]
            if remaining == 0:
                conn.execute("UPDATE goals SET status='completed', updated_at=? WHERE goal_id=?", (now, goal_id))
            else:
                conn.execute("UPDATE goals SET updated_at=? WHERE goal_id=?", (now, goal_id))
            conn.execute("COMMIT")
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            return self._decode_stage(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def reject_stage(
        self, goal_id: str, stage_id: str, dispatch_id: str, reviewer: str, reason: str,
    ) -> dict:
        """Return the reviewed submission for a fresh request, preserving its output and usage."""
        if not reviewer.strip() or not reason.strip():
            raise StageWorkflowError("reviewer and reason are required")
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            changed = conn.execute(
                """UPDATE stages SET state='failed', reviewer=?, notes=?, updated_at=?
                   WHERE goal_id=? AND stage_id=? AND state='submitted' AND active_dispatch_id=?""",
                (reviewer, reason, now, goal_id, stage_id, dispatch_id),
            )
            if changed.rowcount != 1:
                raise StageWorkflowError("only the current submitted dispatch can be returned")
            changed = conn.execute(
                """UPDATE dispatches SET status='rejected', error=?
                   WHERE dispatch_id=? AND goal_id=? AND stage_id=? AND status='completed'""",
                (reason, dispatch_id, goal_id, stage_id),
            )
            if changed.rowcount != 1:
                raise StageWorkflowError("submitted dispatch record is missing or incomplete")
            conn.execute("UPDATE goals SET updated_at=? WHERE goal_id=?", (now, goal_id))
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            conn.execute("COMMIT")
            return self._decode_stage(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def recover_after_restart(self, goal_id: str | None = None) -> list[dict]:
        """Transition unknown `in_flight` stages to `pending_recovery`; never auto-requeue or resurrect `cancelled`."""
        now = _utc_now()
        conn = self._connect()
        recovered: list[dict] = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            if goal_id is not None:
                rows = conn.execute(
                    "SELECT * FROM stages WHERE goal_id=? AND state='in_flight'", (goal_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM stages WHERE state='in_flight'").fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE stages SET state='pending_recovery', updated_at=? WHERE goal_id=? AND stage_id=?",
                    (now, row["goal_id"], row["stage_id"]),
                )
                if row["active_dispatch_id"]:
                    conn.execute(
                        "UPDATE dispatches SET status='pending_recovery' WHERE dispatch_id=? AND status='in_flight'",
                        (row["active_dispatch_id"],),
                    )
                updated = conn.execute(
                    "SELECT * FROM stages WHERE goal_id=? AND stage_id=?",
                    (row["goal_id"], row["stage_id"]),
                ).fetchone()
                recovered.append(self._decode_stage(updated))
            conn.execute("COMMIT")
            return recovered
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def requeue_from_recovery(self, goal_id: str, stage_id: str, operator_note: str) -> dict:
        if not operator_note or not str(operator_note).strip():
            raise StageWorkflowError("operator_note is required for explicit requeue")
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            if not row:
                raise StageWorkflowError(f"stage not found: {goal_id}/{stage_id}")
            if row["state"] == "cancelled":
                raise StageWorkflowError("cannot requeue a cancelled stage")
            if row["state"] != "pending_recovery":
                raise StageWorkflowError(f"stage is not pending_recovery: {row['state']}")
            conn.execute(
                "UPDATE stages SET state='ready', notes=?, active_dispatch_id=NULL, updated_at=? WHERE goal_id=? AND stage_id=?",
                (operator_note, now, goal_id, stage_id),
            )
            conn.execute("COMMIT")
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            return self._decode_stage(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def reverify_and_unlock(self, goal_id: str, stage_id: str) -> dict:
        """Re-verify upstream handoff on disk and transition a `waiting` downstream stage back to `ready`."""
        now = _utc_now()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            if not row:
                raise StageWorkflowError(f"stage not found: {goal_id}/{stage_id}")
            if row["state"] == "cancelled":
                raise StageWorkflowError("cannot unlock a cancelled stage")
            if row["state"] != "waiting":
                raise StageWorkflowError(f"stage is not waiting: {row['state']}")
            dep = row["depends_on"]
            if dep is not None:
                up = conn.execute(
                    "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, dep)
                ).fetchone()
                if not up or up["state"] != "accepted":
                    raise StageWorkflowError(f"upstream stage {dep} is not accepted")
                handoff = json.loads(up["handoff_json"]) if up["handoff_json"] else None
                ok, reason = self.verify_handoff(handoff, goal_id, dep)
                if not ok:
                    raise StageWorkflowError(f"upstream handoff still invalid: {reason}")
            conn.execute(
                "UPDATE stages SET state='ready', active_dispatch_id=NULL, updated_at=? WHERE goal_id=? AND stage_id=?",
                (now, goal_id, stage_id),
            )
            conn.execute("COMMIT")
            updated = conn.execute(
                "SELECT * FROM stages WHERE goal_id=? AND stage_id=?", (goal_id, stage_id)
            ).fetchone()
            return self._decode_stage(updated)
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def run_stage_with_runner(self, goal_id: str, stage_id: str, request_id: str, runner) -> dict:
        claim = self.acquire_dispatch(goal_id, stage_id, request_id)
        if not claim["acquired"]:
            return claim
        dispatch_id = claim["dispatch_id"]
        stage = claim["stage"]
        handoff = claim["upstream_handoff"]
        try:
            result = runner(stage, handoff)
            ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
            output = str(result.get("output", "")) if isinstance(result, dict) else str(result)
            error = str(result.get("error", "")) if isinstance(result, dict) else ""
            usage = result.get("usage") if isinstance(result, dict) else None
        except Exception as exc:
            ok, output, error, usage = False, "", f"{type(exc).__name__}: {exc}", None
        updated_stage = self.complete_dispatch(goal_id, stage_id, dispatch_id, ok=ok, output=output, error=error, usage=usage)
        return {
            "acquired": True,
            "dispatch_id": dispatch_id,
            "ok": ok,
            "output": output,
            "error": error,
            "usage": usage,
            "stage": updated_stage,
        }

    def auto_continue(self, goal_id: str, runner_factory, accept_fn, max_steps: int = 10) -> dict:
        steps: list[dict] = []
        for step_idx in range(max_steps):
            goal = self.get_goal(goal_id)
            ready = [s for s in goal["stages"] if s["state"] == "ready"]
            if not ready:
                break
            stage = ready[0]
            req_id = f"auto-{goal_id}-{stage['stage_id']}-{step_idx}-{uuid.uuid4().hex[:6]}"
            runner = runner_factory(stage)
            run_res = self.run_stage_with_runner(goal_id, stage["stage_id"], req_id, runner)
            step_record = {"stage_id": stage["stage_id"], "run": run_res, "accepted": False}
            if run_res.get("acquired") and run_res.get("ok"):
                accepted, artifacts, notes = accept_fn(stage, run_res)
                if accepted:
                    acc_stage = self.accept_stage(
                        goal_id,
                        stage["stage_id"],
                        reviewer="controller_auto_accept",
                        artifact_paths=artifacts,
                        notes=notes,
                    )
                    step_record["accepted"] = True
                    step_record["handoff_sha256"] = acc_stage["handoff_sha256"]
            steps.append(step_record)
            if not step_record["accepted"]:
                break
        return {"goal": self.get_goal(goal_id), "steps": steps}
