"""Persistent stage checkpoints with hot-swap handoff.

Only the Python standard library is used.  Business data is stored in a
caller-specified ordinary directory; .model-desk is never touched.

Public API
----------
CheckpointStore(directory)       -- bind to a plain directory for persistence
  .create(identity, artifacts=None) -> dict
  .transition(task_id, to_state, *, actor, evidence=None, reason=None) -> dict
  .pause(task_id, *, actor, completed, uncompleted, reason, next_steps,
         artifacts=None) -> dict
  .accept(task_id, *, reviewer, evidence_per_item) -> dict
  .cancel(task_id, *, actor, reason) -> dict
  .handoff(task_id, *, new_actor, confirm_read) -> dict
  .load(task_id) -> dict
  .list_tasks(*, project=None, goal=None) -> list[dict]
  .verify_artifacts(task_id, paths) -> dict

Identity fields
---------------
Every checkpoint carries ``project``, ``goal``, ``stage``, ``task`` -- all
plain non-empty strings set at creation and immutable thereafter.

State machine
-------------
planned -> running -> review -> accepted
                |          ^
                v          |
             blocked --> running (unblock re-enters running)
Any state except accepted/cancelled -> cancelled (terminal, no revival)
review -> accepted (only via .accept with per-item evidence from an
          independent reviewer)

Concurrency
-----------
Each checkpoint file embeds a monotonic ``revision`` counter.  Every
write loads the current revision, increments it, and performs an atomic
rename-into-place so that two concurrent writers never silently overwrite
each other (optimistic locking).

Handoff
-------
.pause() freezes a task at its current state and records progress.
.handoff() may only be called on a paused or accepted task; the new
actor must confirm reading the checkpoint (confirm_read=True) and pass
identity checks (same project, same goal, artifact SHA-256 match against
real files via *paths* mapping).

evidence.py interop
-------------------
Artifact SHA-256 hashes are recorded and verified using plain
hashlib.sha256; the module does *not* import evidence.py internals.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager

__all__ = ["CheckpointError", "CheckpointStore", "STATES"]

_CHUNK = 64 * 1024

# ------------------------------------------------------------------ #
# State machine
# ------------------------------------------------------------------ #
STATES = frozenset({
    "planned", "running", "review", "accepted", "blocked", "cancelled",
})
_TERMINAL = frozenset({"accepted", "cancelled"})

# from_state -> {allowed to_states}
_TRANSITIONS: dict[str, set[str]] = {
    "planned":   {"running", "cancelled"},
    "running":   {"review", "blocked", "cancelled"},
    "review":    {"accepted", "cancelled"},
    "blocked":   {"running", "cancelled"},
}


class CheckpointError(Exception):
    """Raised for any rejected operation.  Messages never contain file data."""


# ------------------------------------------------------------------ #
# SHA-256 helper
# ------------------------------------------------------------------ #
def _sha256_file(path: str) -> str:
    """Compute SHA-256 hex digest of a regular file."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError as exc:
        raise CheckpointError("cannot read artifact: %s" % exc) from None
    return digest.hexdigest()


# ------------------------------------------------------------------ #
# Atomic JSON persistence with optimistic locking
# ------------------------------------------------------------------ #
def _load_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise CheckpointError("checkpoint not found: %s" % os.path.basename(path)) from None
    except (json.JSONDecodeError, OSError) as exc:
        raise CheckpointError("cannot read checkpoint: %s" % exc) from None


@contextmanager
def _writer_lock(path):
    """OS-owned nonblocking lock; crash releases ownership, file stays reusable.

    Never unlink a lock file: another writer could still hold its inode.
    Callers receive a conflict rather than an implicit retry or lost update.
    """
    with open(path + '.lock', 'a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise CheckpointError('version conflict: concurrent writer') from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write(path: str, data: dict, expected_revision: int) -> dict:
    """Hold the writer lock across version comparison and atomic replacement."""
    with _writer_lock(path):
        return _write_locked(path, data, expected_revision)


def _write_locked(path: str, data: dict, expected_revision: int) -> dict:
    """Write *data* atomically with optimistic lock on *expected_revision*.

    1. Serialise to a temp file in the same directory.
    2. If the target already exists, re-read its revision and compare.
    3. ``os.replace`` into place (atomic on both POSIX and Windows).
    """
    new_revision = expected_revision + 1
    data = dict(data, revision=new_revision)
    blob = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp", prefix=".ckpt_")
    try:
        with os.fdopen(fd, 'wb') as handle:
            fd = -1
            handle.write(blob.encode('utf-8'))
            handle.flush()
            os.fsync(handle.fileno())
        # Re-verify revision right before replace
        if os.path.exists(path):
            current = _load_json(path)
            if current.get("revision") != expected_revision:
                raise CheckpointError(
                    "version conflict: expected revision %d but found %d"
                    % (expected_revision, current.get("revision", -1))
                )
        else:
            raise CheckpointError('version conflict: checkpoint disappeared')
        os.replace(tmp, path)
    except CheckpointError:
        raise
    except Exception as exc:
        raise CheckpointError("atomic write failed: %s" % exc) from None
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
    return data


# ------------------------------------------------------------------ #
# Validation helpers
# ------------------------------------------------------------------ #
def _require_str(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CheckpointError("%s must be a non-empty string" % name)
    return value.strip()


def _require_list_of_str(value, name: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise CheckpointError("%s must be a non-empty list of strings" % name)
    return [_require_str(v, name + " element") for v in value]


def _hash_artifacts(artifacts: dict[str, str] | None) -> dict[str, dict]:
    """Return {label: {"path": abspath, "sha256": hex}} for each artifact.

    *artifacts* maps human labels to file paths.  Paths are resolved to
    absolute so that handoff verification works from a different cwd.
    """
    if artifacts is None:
        return {}
    if not isinstance(artifacts, dict):
        raise CheckpointError("artifacts must be a dict of {label: filepath}")
    result: dict[str, dict] = {}
    for label, path in artifacts.items():
        _require_str(label, "artifact label")
        path = _require_str(path, "artifact path")
        abspath = os.path.realpath(path)
        if not os.path.isfile(abspath):
            raise CheckpointError("artifact not found: %s" % path)
        result[label] = {"path": abspath, "sha256": _sha256_file(abspath)}
    return result


def _validate_evidence_per_item(evidence_per_item):
    """Each item must be {item: str, verdict: "pass"|"fail", evidence: str}."""
    if not isinstance(evidence_per_item, list) or not evidence_per_item:
        raise CheckpointError("evidence_per_item must be a non-empty list")
    for entry in evidence_per_item:
        if not isinstance(entry, dict):
            raise CheckpointError("each evidence item must be a dict")
        for key in ("item", "verdict", "evidence"):
            if key not in entry:
                raise CheckpointError("evidence item missing key: %s" % key)
        _require_str(entry["item"], "evidence item")
        _require_str(entry["evidence"], "evidence description")
        if entry["verdict"] not in ("pass", "fail"):
            raise CheckpointError("verdict must be 'pass' or 'fail'")


# ------------------------------------------------------------------ #
# CheckpointStore
# ------------------------------------------------------------------ #
class CheckpointStore:
    """Bind to a plain directory for checkpoint persistence.

    Parameters
    ----------
    directory : str
        Path to an existing or to-be-created directory.  Must not be or
        contain ``.model-desk``.
    """

    def __init__(self, directory: str):
        d = _require_str(directory, "directory")
        parts = [p.rstrip(". ").casefold() for p in d.replace("\\", "/").split("/") if p]
        if ".model-desk" in parts:
            raise CheckpointError("storage in .model-desk is forbidden")
        os.makedirs(d, exist_ok=True)
        self._dir = os.path.realpath(d)

    def _path(self, task_id: str) -> str:
        task_id = _require_str(task_id, "task_id")
        if "/" in task_id or "\\" in task_id or ".." in task_id or ":" in task_id or "\x00" in task_id:
            raise CheckpointError("invalid task_id: %s" % task_id)
        candidate = os.path.realpath(os.path.join(self._dir, task_id + ".json"))
        if os.path.dirname(candidate) != self._dir:
            raise CheckpointError("task_id escapes store: %s" % task_id)
        return candidate

    # -- create -------------------------------------------------------- #
    def create(self, identity: dict, *,
               artifacts: dict[str, str] | None = None) -> dict:
        """Create a new checkpoint in ``planned`` state.

        Parameters
        ----------
        identity : dict
            Must contain ``project``, ``goal``, ``stage``, ``task`` as
            non-empty strings.
        artifacts : dict[str, str] | None
            {label: filepath}.  SHA-256 of each file is recorded along
            with its absolute path.

        Returns
        -------
        dict  -- the persisted checkpoint record (revision 0).
        """
        for key in ("project", "goal", "stage", "task"):
            if key not in identity:
                raise CheckpointError("identity missing key: %s" % key)
            _require_str(identity[key], key)

        task_id = uuid.uuid4().hex[:12]
        path = self._path(task_id)
        if os.path.exists(path):  # pragma: no cover -- uuid collision
            raise CheckpointError("task_id collision: %s" % task_id)

        now = time.time()
        record = {
            "task_id": task_id,
            "identity": {k: identity[k].strip() for k in ("project", "goal", "stage", "task")},
            "state": "planned",
            "revision": 0,
            "created_at": now,
            "updated_at": now,
            "history": [],
            "artifacts": _hash_artifacts(artifacts),
            "pause_record": None,
        }
        blob = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True)
        fd, tmp = tempfile.mkstemp(dir=self._dir, suffix=".tmp", prefix=".ckpt_")
        try:
            os.write(fd, blob.encode("utf-8"))
            os.close(fd)
            fd = -1
            os.rename(tmp, path)
        finally:
            if fd >= 0:
                os.close(fd)
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
        return record

    # -- load / list --------------------------------------------------- #
    def load(self, task_id: str) -> dict:
        """Load and return a checkpoint record by task_id."""
        _require_str(task_id, "task_id")
        return _load_json(self._path(task_id))

    def list_tasks(self, *, project: str | None = None,
                   goal: str | None = None) -> list[dict]:
        """List checkpoint summaries, optionally filtered by project/goal."""
        result = []
        for name in sorted(os.listdir(self._dir)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(self._dir, name)
            try:
                rec = _load_json(path)
            except CheckpointError:
                continue
            ident = rec.get("identity", {})
            if project and ident.get("project") != project:
                continue
            if goal and ident.get("goal") != goal:
                continue
            result.append({
                "task_id": rec.get("task_id"),
                "identity": ident,
                "state": rec.get("state"),
                "revision": rec.get("revision"),
            })
        return result

    # -- transition ---------------------------------------------------- #
    def transition(self, task_id: str, to_state: str, *,
                   actor: str, evidence: str | None = None,
                   reason: str | None = None) -> dict:
        """Move a task to a new state following the state machine.

        ``running -> review`` is the *only* way execution completion is
        recorded.  ``review -> accepted`` is forbidden here; use
        ``.accept()`` with per-item evidence from an independent reviewer.

        Parameters
        ----------
        task_id : str
        to_state : str
            One of the STATES values, except ``accepted`` and ``cancelled``
            which have dedicated methods.
        actor : str
        evidence : str | None -- free-text note (not acceptance evidence)
        reason : str | None -- required when transitioning to ``blocked``
        """
        _require_str(task_id, "task_id")
        _require_str(actor, "actor")
        to_state = _require_str(to_state, "to_state")
        if to_state not in STATES:
            raise CheckpointError("unknown state: %s" % to_state)
        if to_state == "accepted":
            raise CheckpointError(
                "accepted requires independent review; use .accept()"
            )
        if to_state == "cancelled":
            raise CheckpointError("use .cancel() for cancellation")

        rec = self.load(task_id)
        current = rec["state"]
        if current in _TERMINAL:
            raise CheckpointError("cannot transition from terminal state: %s" % current)
        allowed = _TRANSITIONS.get(current, set())
        if to_state not in allowed:
            raise CheckpointError(
                "transition %s -> %s is not allowed" % (current, to_state)
            )
        if to_state == "blocked" and not reason:
            raise CheckpointError("reason is required for blocked")

        entry: dict = {
            "from": current, "to": to_state,
            "actor": actor, "timestamp": time.time(),
        }
        if evidence:
            entry["evidence"] = evidence
        if reason:
            entry["reason"] = reason

        rec["state"] = to_state
        rec["updated_at"] = time.time()
        rec["history"].append(entry)
        return _atomic_write(self._path(task_id), rec, rec["revision"])

    # -- accept (independent reviewer) --------------------------------- #
    def accept(self, task_id: str, *, reviewer: str,
               evidence_per_item: list[dict]) -> dict:
        """Accept a task currently in ``review`` state.

        Parameters
        ----------
        reviewer : str
            Must differ from the last actor who transitioned the task into
            ``review`` (independent review requirement).
        evidence_per_item : list[dict]
            Each element: ``{"item": str, "verdict": "pass"|"fail",
            "evidence": str}``.  All verdicts must be ``"pass"`` for
            acceptance.
        """
        _require_str(task_id, "task_id")
        _require_str(reviewer, "reviewer")
        _validate_evidence_per_item(evidence_per_item)

        if any(e["verdict"] != "pass" for e in evidence_per_item):
            raise CheckpointError("all verdicts must be 'pass' to accept")

        rec = self.load(task_id)
        if rec["state"] != "review":
            raise CheckpointError("accept requires state=review, got %s" % rec["state"])

        # Independent reviewer: cannot be the actor who set review
        last_review_actor = None
        for h in reversed(rec["history"]):
            if h.get("to") == "review":
                last_review_actor = h.get("actor")
                break
        if last_review_actor and reviewer == last_review_actor:
            raise CheckpointError(
                "reviewer must differ from the actor who submitted for review"
            )

        entry = {
            "from": "review", "to": "accepted",
            "actor": reviewer, "timestamp": time.time(),
            "evidence_per_item": evidence_per_item,
        }
        rec["state"] = "accepted"
        rec["updated_at"] = time.time()
        rec["history"].append(entry)
        return _atomic_write(self._path(task_id), rec, rec["revision"])

    # -- cancel (terminal, no revival) --------------------------------- #
    def cancel(self, task_id: str, *, actor: str, reason: str) -> dict:
        """Cancel a task.  Terminal state -- cannot be revived."""
        _require_str(task_id, "task_id")
        _require_str(actor, "actor")
        _require_str(reason, "reason")

        rec = self.load(task_id)
        if rec["state"] in _TERMINAL:
            raise CheckpointError("cannot cancel from terminal state: %s" % rec["state"])

        entry = {
            "from": rec["state"], "to": "cancelled",
            "actor": actor, "timestamp": time.time(),
            "reason": reason,
        }
        rec["state"] = "cancelled"
        rec["updated_at"] = time.time()
        rec["history"].append(entry)
        return _atomic_write(self._path(task_id), rec, rec["revision"])

    # -- pause (snapshot progress for handoff) ------------------------- #
    def pause(self, task_id: str, *, actor: str,
              completed: list[str], uncompleted: list[str],
              reason: str, next_steps: list[str],
              artifacts: dict[str, str] | None = None) -> dict:
        """Pause a non-terminal task, recording progress snapshot.

        The task's state is not changed; a ``pause_record`` is attached
        carrying completed/uncompleted/reason/next_steps and artifact
        SHA-256 hashes.

        Parameters
        ----------
        completed : list[str]      -- items finished
        uncompleted : list[str]    -- items remaining
        reason : str               -- why pausing
        next_steps : list[str]     -- what the next actor should do
        artifacts : dict | None    -- {label: filepath}, SHA-256 recorded
        """
        _require_str(task_id, "task_id")
        _require_str(actor, "actor")
        completed = _require_list_of_str(completed, "completed")
        uncompleted = _require_list_of_str(uncompleted, "uncompleted")
        _require_str(reason, "reason")
        next_steps = _require_list_of_str(next_steps, "next_steps")

        rec = self.load(task_id)
        if rec["state"] in _TERMINAL:
            raise CheckpointError("cannot pause a terminal task")

        artifact_hashes = _hash_artifacts(artifacts)

        rec["pause_record"] = {
            "actor": actor,
            "timestamp": time.time(),
            "completed": completed,
            "uncompleted": uncompleted,
            "reason": reason,
            "next_steps": next_steps,
            "artifacts": artifact_hashes,
        }
        rec["updated_at"] = time.time()
        # Merge new artifact hashes into the top-level artifact registry
        rec["artifacts"].update(artifact_hashes)
        return _atomic_write(self._path(task_id), rec, rec["revision"])

    # -- handoff ------------------------------------------------------- #
    def handoff(self, task_id: str, *, new_actor: str,
                confirm_read: bool,
                expected_project: str | None = None,
                expected_goal: str | None = None,
                artifact_paths: dict[str, str] | None = None) -> dict:
        """Hand off a paused or accepted task to a new actor.

        Preconditions checked:
        1. Task must not be ``cancelled``, and must have a ``pause_record``
           (paused) or be ``accepted``.
        2. ``confirm_read`` must be ``True``.
        3. ``expected_project`` and ``expected_goal`` are required and must
           match the task's identity.
        4. All recorded artifacts (and any ``artifact_paths`` overrides) have
           their SHA-256 recomputed from disk and compared to the recorded
           digest.

        On success a handoff event is appended to history.
        """
        _require_str(task_id, "task_id")
        _require_str(new_actor, "new_actor")
        if confirm_read is not True:
            raise CheckpointError("new actor must confirm reading the checkpoint")
        expected_project = _require_str(expected_project, "expected_project")
        expected_goal = _require_str(expected_goal, "expected_goal")

        rec = self.load(task_id)
        if rec["state"] == "cancelled":
            raise CheckpointError("cannot hand off a cancelled task")
        is_paused = rec.get("pause_record") is not None
        is_accepted = rec["state"] == "accepted"
        if not is_paused and not is_accepted:
            raise CheckpointError("handoff requires a paused or accepted task")

        ident = rec["identity"]
        if ident["project"] != expected_project:
            raise CheckpointError(
                "project mismatch: expected %s, got %s"
                % (expected_project, ident["project"])
            )
        if ident["goal"] != expected_goal:
            raise CheckpointError(
                "goal mismatch: expected %s, got %s"
                % (expected_goal, ident["goal"])
            )

        if artifact_paths is not None and not isinstance(artifact_paths, dict):
            raise CheckpointError("artifact_paths must be a dict")
        recorded = rec.get("artifacts", {})
        if artifact_paths:
            for label in artifact_paths:
                label_str = _require_str(label, "artifact label")
                if label_str not in recorded:
                    raise CheckpointError("unknown artifact label: %s" % label_str)

        # Verify all recorded artifacts against disk files
        for label, info in recorded.items():
            if isinstance(info, dict):
                expected_sha = info.get("sha256", "")
                default_path = info.get("path")
            else:
                expected_sha = info
                default_path = None
            path = (artifact_paths or {}).get(label, default_path)
            path = _require_str(path, "artifact path for %s" % label)
            actual_sha = _sha256_file(path)
            if actual_sha != expected_sha:
                raise CheckpointError(
                    "artifact hash mismatch for %s: expected %s, got %s"
                    % (label, expected_sha[:16] + "...", actual_sha[:16] + "...")
                )

        from_actor = "unknown"
        if is_paused and rec["pause_record"]:
            from_actor = rec["pause_record"].get("actor", from_actor)

        entry = {
            "event": "handoff",
            "from_actor": from_actor,
            "to_actor": new_actor,
            "timestamp": time.time(),
        }
        rec["actor"] = new_actor
        rec["updated_at"] = time.time()
        rec["history"].append(entry)
        if is_paused and rec["pause_record"]:
            rec["pause_record"]["handed_off_to"] = new_actor
        return _atomic_write(self._path(task_id), rec, rec["revision"])

    # -- verify_artifacts ---------------------------------------------- #
    def verify_artifacts(self, task_id: str,
                         paths: dict[str, str]) -> dict:
        """Re-hash artifacts on disk and compare to recorded SHA-256.

        Parameters
        ----------
        paths : dict[str, str]
            {label: filepath} for artifacts to verify.

        Returns
        -------
        dict  -- {"ok": bool, "checked": int, "mismatches": [...]}.
        """
        _require_str(task_id, "task_id")
        if not isinstance(paths, dict):
            raise CheckpointError("paths must be a dict of {label: filepath}")
        rec = self.load(task_id)
        recorded = rec.get("artifacts", {})
        mismatches = []
        checked = 0
        for label, path in paths.items():
            label = _require_str(label, "artifact label")
            path = _require_str(path, "artifact path")
            if label not in recorded:
                mismatches.append({"label": label, "reason": "not recorded"})
                continue
            expected = recorded[label]
            if isinstance(expected, dict):
                expected = expected.get("sha256", "")
            checked += 1
            try:
                actual = _sha256_file(path)
            except CheckpointError:
                mismatches.append({"label": label, "expected": expected, "actual": None})
                continue
            if actual != expected:
                mismatches.append({"label": label, "expected": expected, "actual": actual})
        return {"ok": len(mismatches) == 0, "checked": checked, "mismatches": mismatches}
