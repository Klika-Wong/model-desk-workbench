"""Reserved MANUAL model-switch contract for Antigravity.

This module produces a *plan* -- nothing more.  It never launches the
Antigravity app, never logs in, never selects a model, never dispatches a
prompt, never reads quota and never touches account or credential state.

The plan says, in effect: "a human must perform this switch by hand, then
independently observe and confirm the real model before resuming."  The
existence of a plan is NOT evidence that a switch happened.  Calling this
module marks nothing as complete and writes nothing to disk.

Only the Python standard library is used.

Public API
----------
Semantics
---------
* ``prepare_switch`` is read-only.  It validates its inputs, reads a
  bounded JSON checkpoint file *once*, and derives both the metadata and
  the SHA-256 digest from that same byte buffer -- so the reported hash
  always identifies exactly the bytes that were validated.
* Any ambiguity is resolved by a conservative refusal: raise
  :class:`SwitchPlanError` and produce no plan.

Checkpoint interop
------------------
``checkpoints.py`` records are read (never written) read-only.  The
record shape expected is::

    {"task_id": ..., "identity": {"project","goal","stage","task"},
     "state": "planned|running|review|accepted|blocked|cancelled",
     "revision": int >= 0, "pause_record": null | {...}, ...}

A switch plan is only available for a checkpoint that is either

* **accepted** -- state == "accepted", or
* **paused** -- ``pause_record`` is a well-formed pause record (actor,
  reason, next_steps non-empty; completed/uncompleted/next_steps are
  lists of non-empty strings; artifacts is an object) and state is one of
  "planned", "running", "review" or "blocked".

The identity must be complete: ``identity.project`` equals the literal
``project`` argument, and ``identity.goal`` / ``identity.stage`` /
``identity.task``, ``task_id`` and ``revision`` are all present and
well-formed.  ``pause_record`` must be ``null`` (exactly) unless the
checkpoint is being read as paused; it is never accepted as ``false``,
``0``, ``""`` or ``{}``.

History is not required for the decision; a cancelled checkpoint is
rejected even when a stale ``pause_record`` exists.

Limits (documented refusals)
----------------------------
* ``identity.project`` in the checkpoint must equal the literal
  ``project`` argument; it is not resolved through the filesystem.
* Checkpoints, and every path component between ``project`` and the
  checkpoint, must not be a symlink, junction, reparse point or other
  link.  Anything under a ``.model-desk`` path component is rejected.
* Files larger than :data:`MAX_CHECKPOINT_BYTES` are rejected; the size
  is enforced on the bytes actually read, not merely on a prior stat.
* Evidence of the *actual* model after a manual switch is the human's
  responsibility; this module cannot and does not supply it.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat

__all__ = [
    "MAX_CHECKPOINT_BYTES",
    "SwitchPlanError",
    "prepare_switch",
]

#: Upper bound on checkpoint metadata size (bytes) read for validation.
MAX_CHECKPOINT_BYTES = 256 * 1024

#: Path components this module must never read.
_HIDDEN_PATH_COMPONENTS = frozenset({".model-desk", ".git"})

#: States a paused checkpoint may legitimately hold.
_PAUSED_STATES = frozenset({"planned", "running", "review", "blocked"})

#: ``st_file_attributes`` flag for a reparse point (junction / link).
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400

_HAS_FILE_ATTRIBUTES = hasattr(os.stat_result, "st_file_attributes")

_HOST = "antigravity"
_RESERVED_STATE = "manual_switch_required"

_STEPS = [
    "保存当前任务：在继续前先保存当前任务现场，避免人工切换时丢失进度。",
    "打开原始 Antigravity 应用内的模型选择器（不要使用任何自动化或在后台切换）。",
    "在选择器中选择目标模型。",
    "在恢复任务之前，独立地观察并确认实际生效的模型；未亲自确认前不得视为已切换。",
]

_IDENTITY_KEYS = ("project", "goal", "stage", "task")


class SwitchPlanError(Exception):
    """Raised for any refused request.  Messages never contain file data."""


# ------------------------------------------------------------------ #
# Validation helpers
# ------------------------------------------------------------------ #
def _require_str(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SwitchPlanError("%s must be a non-empty string" % name)
    return value.strip()


def _has_hidden_component(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return any(p.rstrip(". ").casefold() in _HIDDEN_PATH_COMPONENTS
               for p in parts if p)


def _is_link(info: "os.stat_result") -> bool:
    """True if an already-lstat'ed entry is a link, junction or reparse point."""
    if stat.S_ISLNK(info.st_mode):
        return True
    if _HAS_FILE_ATTRIBUTES:
        if getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def _link_components(absolute_path: str) -> list[str]:
    """Walk every component of *absolute_path* from the root down.

    Returns the components that are symlinks, junctions or reparse points.
    Never follows a link: each level is inspected with ``lstat``.
    """
    norm = os.path.normpath(os.path.abspath(absolute_path))
    if os.name == "nt":
        drive, rest = os.path.splitdrive(norm)
        current = drive + os.sep
        parts = [p for p in rest.replace("\\", "/").split("/") if p]
    else:
        current = os.sep
        parts = [p for p in norm.split(os.sep) if p]

    offending: list[str] = []
    for part in parts:
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except OSError as exc:
            raise SwitchPlanError("cannot stat path component: %s" % exc) from None
        if _is_link(info):
            offending.append(current)
    return offending


def _resolve_project(project) -> tuple[str, str]:
    """Validate the project.  Returns (resolved_path, literal_argument)."""
    raw = _require_str(project, "project")
    if not os.path.isabs(raw):
        raise SwitchPlanError("project must be an absolute path")
    if _has_hidden_component(raw):
        raise SwitchPlanError("project must not live under a protected directory")
    if _link_components(raw):
        raise SwitchPlanError("project path must not traverse a link or junction")
    if not os.path.isdir(raw):
        raise SwitchPlanError("project directory does not exist")
    real = os.path.realpath(raw)
    if _has_hidden_component(real):
        raise SwitchPlanError("project must not live under a protected directory")
    if os.path.normcase(real) != os.path.normcase(os.path.normpath(raw)):
        raise SwitchPlanError("project path is ambiguous after resolution")
    return real, raw


def _is_within(child: str, parent: str) -> bool:
    """True if *child* is strictly inside *parent* (both real, absolute)."""
    child = os.path.normcase(child)
    parent = os.path.normcase(parent)
    try:
        common = os.path.commonpath([child, parent])
    except ValueError:
        return False
    return common == parent and child != parent


def _resolve_checkpoint(checkpoint_path, project: str) -> tuple[str, str]:
    """Validate checkpoint path.  Returns (absolute_path, project-relative).

    Refuses: non-string/empty, non-absolute, non-existing, any link or
    junction in any component, outside project, anything under a
    protected component, non-regular files, oversized files.
    """
    raw = _require_str(checkpoint_path, "checkpoint_path")
    if not os.path.isabs(raw):
        raise SwitchPlanError("checkpoint_path must be an absolute path")
    if _has_hidden_component(raw):
        raise SwitchPlanError("checkpoint_path must not live under a protected directory")
    if not os.path.exists(raw):
        raise SwitchPlanError("checkpoint_path does not exist")

    offending = _link_components(raw)
    if offending:
        raise SwitchPlanError("checkpoint_path must not be or traverse a symlink/junction")

    real = os.path.realpath(raw)
    if os.path.normcase(real) != os.path.normcase(os.path.normpath(raw)):
        raise SwitchPlanError("checkpoint_path is ambiguous after resolution")
    if _has_hidden_component(real):
        raise SwitchPlanError("checkpoint_path must not live under a protected directory")
    if not _is_within(real, project):
        raise SwitchPlanError("checkpoint_path must be inside project")
    if not os.path.isfile(real):
        raise SwitchPlanError("checkpoint_path must be a regular file")

    try:
        size = os.path.getsize(real)
    except OSError as exc:
        raise SwitchPlanError("cannot stat checkpoint: %s" % exc) from None
    if size > MAX_CHECKPOINT_BYTES:
        raise SwitchPlanError(
            "checkpoint metadata exceeds %d bytes" % MAX_CHECKPOINT_BYTES
        )

    rel = os.path.relpath(os.path.normpath(raw), project).replace("\\", "/")
    return os.path.normpath(raw), rel


def _read_checkpoint(path: str) -> tuple[bytes, dict, str]:
    """Read *path* exactly once, bounded.  Returns (bytes, metadata, sha256).

    Neither the metadata nor the digest is derived from anything except the
    single buffer returned here; the size limit is enforced on that buffer.
    """
    try:
        with open(path, "rb") as fh:
            blob = fh.read(MAX_CHECKPOINT_BYTES + 1)
    except OSError as exc:
        raise SwitchPlanError("cannot read checkpoint: %s" % exc) from None
    if len(blob) > MAX_CHECKPOINT_BYTES:
        raise SwitchPlanError(
            "checkpoint metadata exceeds %d bytes" % MAX_CHECKPOINT_BYTES
        )

    digest = hashlib.sha256(blob).hexdigest()

    try:
        data = json.loads(blob.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SwitchPlanError("checkpoint is not valid JSON: %s" % exc) from None
    if not isinstance(data, dict):
        raise SwitchPlanError("checkpoint must be a JSON object")
    return blob, data, digest


def _check_pause_record(record) -> None:
    """A pause record must be a well-formed object; never ``false``, ``0`` or ``""``."""
    if not isinstance(record, dict):
        raise SwitchPlanError("checkpoint pause_record must be an object")
    _require_str(record.get("actor"), "pause_record.actor")
    _require_str(record.get("reason"), "pause_record.reason")
    for key in ("completed", "uncompleted", "next_steps"):
        value = record.get(key)
        if not isinstance(value, list) or not value:
            raise SwitchPlanError("pause_record.%s must be a non-empty list" % key)
        if any(not isinstance(item, str) or not item.strip() for item in value):
            raise SwitchPlanError(
                "pause_record.%s must contain non-empty strings" % key
            )
    if not isinstance(record.get("artifacts"), dict):
        raise SwitchPlanError("pause_record.artifacts must be an object")


def _checkpoint_state(meta: dict, project_arg: str) -> dict:
    """Verify identity, state and pause metadata.  Returns observed identity."""
    task_id = _require_str(meta.get("task_id"), "task_id")

    identity = meta.get("identity")
    if not isinstance(identity, dict):
        raise SwitchPlanError("checkpoint identity missing")
    clean_identity = {}
    for key in _IDENTITY_KEYS:
        clean_identity[key] = _require_str(identity.get(key), "identity.%s" % key)
    if clean_identity["project"] != project_arg:
        raise SwitchPlanError("checkpoint project identity does not match project")

    state = _require_str(meta.get("state"), "state")
    if state == "cancelled":
        raise SwitchPlanError("cancelled checkpoint cannot be switched")

    revision = meta.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise SwitchPlanError("revision must be a non-negative integer")

    # Any pause_record that is present must be null or a full pause object;
    # false / 0 / "" / {} are refused even alongside an accepted state.
    pause_record = meta.get("pause_record")
    if pause_record is not None:
        _check_pause_record(pause_record)

    if state == "accepted":
        observed = "accepted"
    elif state in _PAUSED_STATES:
        if pause_record is None:
            raise SwitchPlanError(
                "checkpoint is not paused: pause_record is null (state=%s)" % state
            )
        observed = "paused"
    else:
        # Includes "planned" without pause data and any unknown label.
        raise SwitchPlanError(
            "checkpoint is neither paused nor accepted (state=%s)" % state
        )

    return {
        "checkpoint_state": observed,
        "task_id": task_id,
        "revision": revision,
        "goal": clean_identity["goal"],
        "stage": clean_identity["stage"],
        "task": clean_identity["task"],
    }


# ------------------------------------------------------------------ #
# Public entry point
# ------------------------------------------------------------------ #
def prepare_switch(project, current_model, target_model, reason,
                   checkpoint_path) -> dict:
    """Build a manual model-switch plan.  Read-only; never switches.

    Parameters
    ----------
    project : str
        Existing absolute project directory, containing no links/junctions.
    current_model, target_model : str
        Non-empty, distinct model names (from the operator's own
        observation -- this function cannot verify model availability).
    reason : str
        Non-empty, explicit reason for the switch.
    checkpoint_path : str
        Existing absolute checkpoint JSON inside *project*, not under a
        protected directory and not reached through a link/junction.

    Returns
    -------
    dict
        JSON-serialisable plan with ``status == "manual_switch_required"``
        and ``automatic == False``.

    Raises
    ------
    SwitchPlanError
        On any validation failure or ambiguous checkpoint state.
    """
    project_real, project_arg = _resolve_project(project)

    cur = _require_str(current_model, "current_model")
    tgt = _require_str(target_model, "target_model")
    if cur == tgt:
        raise SwitchPlanError("current_model and target_model must differ")
    why = _require_str(reason, "reason")

    ck_abs, ck_rel = _resolve_checkpoint(checkpoint_path, project_real)
    blob, meta, ck_sha = _read_checkpoint(ck_abs)
    observed = _checkpoint_state(meta, project_arg)

    return {
        "status": _RESERVED_STATE,
        "automatic": False,
        "host": _HOST,
        "identity": {
            "project": project_arg,
            "task_id": observed["task_id"],
            "goal": observed["goal"],
            "stage": observed["stage"],
            "task": observed["task"],
            "revision": observed["revision"],
            "checkpoint_state": observed["checkpoint_state"],
        },
        "models": {
            "current": cur,
            "target": tgt,
            # No provider/account call is made; candidates are unknown.
            "availability_evidence": "unknown",
        },
        "reason": why,
        "checkpoint": {
            "relative_path": ck_rel,
            "sha256": ck_sha,
            "byte_length": len(blob),
        },
        "steps": list(_STEPS),
        "completes_switch": False,
        "notes": (
            "本计划仅指示人工切换；计划存在不代表模型已切换。"
            "切换后必须由人独立观察并确认实际模型后才能恢复任务。"
            "本模块未访问账户、未读取配额、未提供自动回退。"
        ),
        "limits": [
            "不启动应用、不登录、不自动选择模型、不派发提示、不推断配额",
            "模型可用性未经任何提供方证据验证（availability_evidence=unknown）",
            "不提供自动回退；切换失败需人工判断",
            "切换是否完成必须由人独立观察确认，本模块无法验证",
        ],
    }
