"""Real executor runners (OpenCode CLI & WorkBuddy ACP) for StageController with CallLedger recording."""
from __future__ import annotations

import errno
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import select
import shutil
import subprocess
from contextlib import closing, contextmanager
from threading import Thread
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from first_use import write_json
from worktree_runner import _is_link, _workbench_file_lock
from task_process import TaskCancelled, TaskProcess, run_task
from call_ledger import CallLedger
from context_archive import ContextArchive
from memory_flow import MemoryFlowError
import model_strength_switch as mss
from usage_import import import_events


DEFAULT_OPENCODE_CANDIDATES = (
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\ai.opencode.desktop\resources\opencode-cli.exe"),
    os.path.expandvars(r"%USERPROFILE%\.opencode\bin\opencode.exe"),
)
DEFAULT_WB_HOME = ""
DEFAULT_WB_PROFILE = str(Path.home() / ".workbuddy")


class StageInterrupted(RuntimeError):
    """Raised when a caller-requested cancellation stops a stage."""


class StageContextError(RuntimeError):
    """Raised when explicitly selected context archive blocks cannot be used.

    The stage is refused before dispatch instead of claiming a complete
    handoff that was never actually injected into the prompt.
    """


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise StageInterrupted("用户取消运行")


def _read_lines(stream, *, budget=None) -> Queue:
    lines = Queue()

    def collect():
        try:
            if budget is None:
                for line in stream:
                    lines.put(line)
                return
            # Bound the ACP envelope as well as the decoded output. A stream
            # without newlines must not grow the reader or its queue forever.
            remaining = budget.remaining * 2 + 65536
            while line := stream.readline(remaining + 1):
                remaining -= max(128, len(line.encode("utf-8", "replace")))
                if remaining < 0:
                    budget.reason = "output_limit"
                    break
                lines.put(line)
        finally:
            lines.put(None)

    Thread(target=collect, daemon=True).start()
    return lines


def _next_line(lines: Queue, deadline: float | None, operation: str, cancel_event=None) -> str | None:
    while True:
        _check_cancel(cancel_event)
        _ensure_deadline(deadline, operation)
        remaining = None if deadline is None else max(0, deadline - time.monotonic())
        wait = remaining
        if cancel_event is not None:
            wait = 0.1 if remaining is None else min(remaining, 0.1)
        try:
            return lines.get(timeout=wait)
        except Empty:
            _ensure_deadline(deadline, operation)


def _ensure_deadline(deadline: float | None, operation: str) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError(f"{operation} timed out")


def _bounded_timeout(deadline: float | None, default: float, operation: str) -> float:
    if deadline is None:
        return default
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"{operation} timed out")
    return max(0.05, min(default, remaining))


_CONTEXT_SPEC_FIELDS = {"task_id", "session_id", "block_ids", "char_budget"}
_DEFAULT_CONTEXT_BUDGET = 4000
_MIN_CONTEXT_BUDGET = 100
_MAX_CONTEXT_BUDGET = 20000
_MAX_CONTEXT_BLOCKS = 50
_BLOCK_ID_RE = re.compile(r"[0-9a-f]{32}")


def _handoff_prompt(handoff: dict | None) -> str:
    if not handoff:
        return ""
    paths = [artifact["path"] for artifact in handoff.get("artifacts", [])]
    text = f"\n\n[VERIFIED_UPSTREAM_HANDOFF sha256={handoff['handoff_sha256']}]\n"
    text += "已验收产物（项目相对路径）：" + json.dumps(paths, ensure_ascii=False)
    return text


def normalize_context_spec(spec) -> dict | None:
    """Validate an explicit archive selection; ``None`` means "no archive"."""
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise StageContextError("阶段归档选择必须是对象")
    unknown = set(spec) - _CONTEXT_SPEC_FIELDS
    if unknown:
        raise StageContextError("阶段归档选择包含未知字段：" + ", ".join(sorted(unknown)))
    task_id = spec.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128:
        raise StageContextError("显式归档块必须指定 1-128 字符的 task_id 作用域")
    session_id = spec.get("session_id")
    if session_id is not None:
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 128:
            raise StageContextError("session_id 必须是非空字符串且不超过 128 字符")
        session_id = session_id.strip()
    block_ids = spec.get("block_ids")
    if not isinstance(block_ids, list) or not 1 <= len(block_ids) <= _MAX_CONTEXT_BLOCKS:
        raise StageContextError(f"请选择 1-{_MAX_CONTEXT_BLOCKS} 个归档压缩块")
    cleaned: list[str] = []
    for block_id in block_ids:
        if not isinstance(block_id, str) or not _BLOCK_ID_RE.fullmatch(block_id):
            raise StageContextError("归档块 ID 必须是 32 位小写十六进制字符串")
        if block_id in cleaned:
            raise StageContextError("归档块 ID 不能重复")
        cleaned.append(block_id)
    budget = spec.get("char_budget", _DEFAULT_CONTEXT_BUDGET)
    if type(budget) is not int or not _MIN_CONTEXT_BUDGET <= budget <= _MAX_CONTEXT_BUDGET:
        raise StageContextError(
            f"char_budget 必须是 {_MIN_CONTEXT_BUDGET}-{_MAX_CONTEXT_BUDGET} 的整数")
    return {
        "task_id": task_id.strip(),
        "session_id": session_id,
        "block_ids": cleaned,
        "char_budget": budget,
    }


def _stage_context_spec(stage: dict) -> dict | None:
    spec = stage.get("context")
    if spec is None:
        spec = stage.get("context_archive")
    return normalize_context_spec(spec)


def _expand_selected_blocks(project_root, spec: dict, archive=None) -> list[dict]:
    archive = archive or ContextArchive(project_root)
    blocks: list[dict] = []
    for block_id in spec["block_ids"]:
        try:
            block = archive.expand(
                block_id,
                recursive=False,
                task_id=spec["task_id"],
                session_id=spec.get("session_id"),
            )
        except MemoryFlowError as exc:
            # Missing block, wrong task/session scope or wrong project all end
            # here. Refuse dispatch rather than pretend the handoff is whole.
            raise StageContextError(
                f"归档块不可用或作用域不符（block_id={block_id}）：{exc}"
            ) from exc
        blocks.append(block)
    return blocks


def validate_stage_context(project_root, spec) -> dict | None:
    """Check explicit archive scope before any dispatch claim is made."""
    normalized = normalize_context_spec(spec)
    if normalized is None:
        return None
    _expand_selected_blocks(project_root, normalized)
    return normalized


def build_context_section(project_root, spec, *, archive=None) -> tuple[str, dict]:
    """Render selected summaries under a bounded character budget.

    Each block keeps its tier and block_id header. Source content is trimmed to
    the remaining budget with an explicit truncation marker; omitted blocks and
    truncation are recorded in the returned audit.
    """
    normalized = normalize_context_spec(spec)
    blocks = _expand_selected_blocks(project_root, normalized, archive=archive)
    budget = normalized["char_budget"]
    used = 0
    included: list[str] = []
    omitted: list[str] = []
    block_audit: list[dict] = []
    chunks: list[str] = []
    truncated = False
    scope = normalized["task_id"]
    if normalized.get("session_id"):
        scope += f"/{normalized['session_id']}"
    chunks.append(
        f"\n\n[ACTIVE_CONTEXT_ARCHIVE task_id={normalized['task_id']} "
        f"session_id={normalized.get('session_id') or '-'} "
        f"budget_chars={budget}]\n"
        "以下为显式选择的归档摘要块（原文可按 block_id 回溯）："
    )
    for block in blocks:
        content = str(block.get("content") or "")
        remaining = budget - used
        if remaining <= 0:
            omitted.append(block["id"])
            truncated = True
            continue
        included_chars = min(len(content), remaining)
        body = content[:included_chars]
        block_truncated = included_chars < len(content)
        if block_truncated:
            body += (f"\n[截断：另有 {len(content) - included_chars} 字符未注入，"
                     f"原文可按 block_id 回溯]")
            truncated = True
        chunks.append(
            f"--- context_block_id={block['id']} tier={block.get('tier')} "
            f"chars={included_chars}/{len(content)} ---\n{body}"
        )
        included.append(block["id"])
        used += included_chars
        block_audit.append({
            "block_id": block["id"],
            "tier": block.get("tier"),
            "included_chars": included_chars,
            "total_chars": len(content),
            "truncated": block_truncated,
        })
    audit = {
        "project": str(Path(project_root).resolve()),
        "task_id": normalized["task_id"],
        "session_id": normalized.get("session_id"),
        "scope": scope,
        "requested_block_ids": list(normalized["block_ids"]),
        "block_ids": included,
        "blocks": block_audit,
        "omitted_block_ids": omitted,
        "char_budget": budget,
        "chars_used": used,
        "truncated": truncated,
    }
    return "\n".join(chunks), audit


def prepare_stage_prompt(project_root, stage: dict, handoff: dict | None, *,
                         archive=None) -> tuple[str, dict | None]:
    """Build the exact prompt sent to an executor plus its context audit."""
    prompt = str(stage.get("prompt") or "")
    audit = None
    spec = _stage_context_spec(stage)
    if spec is not None:
        section, audit = build_context_section(project_root, spec, archive=archive)
        prompt += section
    prompt += _handoff_prompt(handoff)
    if audit is not None:
        audit["handoff_sha256"] = (handoff or {}).get("handoff_sha256")
        audit["artifact_paths"] = [
            artifact.get("path") for artifact in (handoff or {}).get("artifacts", [])
            if isinstance(artifact, dict)
        ]
    return prompt, audit


def _stage_prompt(stage: dict, handoff: dict | None, *, project_root=None,
                  archive=None) -> str:
    """Backward-compatible prompt builder used by existing call sites/tests."""
    prompt, _ = prepare_stage_prompt(project_root, stage, handoff, archive=archive)
    return prompt


def _stage_context_path(project_root) -> Path:
    return Path(project_root).resolve() / ".workbench" / "stage-context.json"


def _stage_context_temps(path):
    if _is_link(path.parent):
        return []
    return [p for p in path.parent.glob("stage-context.*.tmp")
            if re.fullmatch(r"stage-context\.[0-9a-f]{32}\.tmp", p.name)]


def _discard_stage_temps(candidates):
    # Called under the same project lock that protects creation and replacement.
    for candidate in candidates:
        try:
            if candidate.is_file() and not _is_link(candidate):
                candidate.unlink(missing_ok=True)
        except PermissionError:
            continue  # Retry on a later open or save if the file is in use.


def recover_stage_context(project_root):
    """Remove abandoned selections without waiting for an active publisher."""
    path = _stage_context_path(project_root)
    candidates = _stage_context_temps(path)
    if candidates:
        try:
            with _workbench_file_lock(path.with_suffix(".lock"), "阶段上下文", wait=False) as acquired:
                if acquired:
                    _discard_stage_temps(candidates)
        except PermissionError:
            pass  # A read-only project can still show its last committed selection.


def _safe_component(value, field: str) -> str:
    text = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", text):
        raise StageContextError(f"{field} 含有不安全的路径字符")
    return text


def save_stage_context(project_root, goal_id: str, stage_id: str, spec) -> dict | None:
    """Persist the explicit archive selection for one stage (project-local)."""
    goal = _safe_component(goal_id, "goal_id")
    stage = _safe_component(stage_id, "stage_id")
    normalized = normalize_context_spec(spec)
    path = _stage_context_path(project_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _workbench_file_lock(path.with_suffix(".lock"), "阶段上下文"):
        _discard_stage_temps(_stage_context_temps(path))
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = {"version": 1, "stages": {}}
        stages = data.setdefault("stages", {})
        key = f"{goal}/{stage}"
        if normalized is None:
            stages.pop(key, None)
        else:
            stages[key] = normalized
        write_json(path, data)
    return normalized


def load_stage_context(project_root, goal_id: str, stage_id: str) -> dict | None:
    goal = _safe_component(goal_id, "goal_id")
    stage = _safe_component(stage_id, "stage_id")
    recover_stage_context(project_root)
    path = _stage_context_path(project_root)
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return normalize_context_spec((data.get("stages") or {}).get(f"{goal}/{stage}"))


def _retry_audit_sharing_error(operation, *args):
    # Windows may briefly deny both replacement and opening the old name while
    # the desktop is reading a dispatch. Keep permanent permission errors visible.
    deadline = time.monotonic() + 1
    while True:
        try:
            return operation(*args)
        except PermissionError as exc:
            code = getattr(exc, "winerror", None)
            sharing_error = code in (5, 32, 33) or (code is None and exc.errno == errno.EACCES)
            if os.name != "nt" or not sharing_error or time.monotonic() >= deadline:
                raise
            time.sleep(.01)


def record_context_audit(project_root, goal_id: str, stage_id: str,
                         dispatch_id: str, audit: dict) -> Path:
    """Persist the actual referenced block IDs for later source auditing."""
    goal = _safe_component(goal_id, "goal_id")
    stage = _safe_component(stage_id, "stage_id")
    dispatch = _safe_component(dispatch_id, "dispatch_id")
    folder = (Path(project_root).resolve() / ".workbench" / "stage-context-audit"
              / goal / stage)
    if folder.resolve() != folder:
        raise StageContextError("阶段审计目录无效")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{dispatch}.json"
    payload = {
        "schema": 1,
        "goal_id": goal,
        "stage_id": stage,
        "dispatch_id": dispatch,
        **(audit if isinstance(audit, dict) else {}),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    # A killed writer leaves at most one unpublished file in this stage.
    # Reclaim it only after acquiring the same lock as every publisher.
    pending = folder / ".stage-audit.pending.tmp"
    with _workbench_file_lock(folder / ".stage-audit.lock", "阶段审计"):
        pending.unlink(missing_ok=True)
        try:
            with pending.open("x", encoding="utf-8") as stream:
                stream.write(text)
            _retry_audit_sharing_error(pending.replace, path)
        finally:
            pending.unlink(missing_ok=True)
    return path


def load_context_audit(project_root, goal_id: str, stage_id: str,
                       dispatch_id: str) -> dict | None:
    try:
        goal = _safe_component(goal_id, "goal_id")
        stage = _safe_component(stage_id, "stage_id")
        dispatch = _safe_component(dispatch_id, "dispatch_id")
    except StageContextError:
        return None
    path = (Path(project_root).resolve() / ".workbench" / "stage-context-audit"
            / goal / stage / f"{dispatch}.json")
    if not path.is_file():
        return None
    return json.loads(_retry_audit_sharing_error(path.read_text, "utf-8"))


def resolve_opencode_cli(explicit: str | None = None) -> str:
    if explicit and Path(explicit).is_file():
        return str(Path(explicit).resolve())
    found = shutil.which("opencode") or shutil.which("opencode-cli")
    if found:
        return found
    for cand in DEFAULT_OPENCODE_CANDIDATES:
        if cand and Path(cand).is_file():
            return cand
    raise FileNotFoundError("OpenCode CLI binary not found")


def _opencode_proxy_env() -> dict[str, str]:
    from first_use import proxy_env
    return proxy_env()


def run_gemini_stage(project_root, stage, handoff, *, executable=None, timeout=180,
                     ledger=None, call_id=None, task_id=None, attempt=1,
                     cancel_event=None) -> dict:
    """Run a Gemini CLI stage using the user's CLI login."""
    _check_cancel(cancel_event)
    from cli_dialogue import executable as host_command
    command = host_command("gemini", executable)
    proj = Path(project_root).resolve(strict=True)
    model = str(stage["model"])
    if stage.get("effort", "default") != "default":
        raise ValueError("Gemini CLI 阶段仅支持默认思考档次")
    from harness_keys import BoundOutput, launch_env
    base = _opencode_proxy_env()
    env = launch_env("gemini", base)
    bound_output = BoundOutput("gemini", base, env)
    catalog = run_task(
        [*command, "--list-models"], input=None, cancel_event=cancel_event, cwd=str(proj), env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    available = {line.split(" (")[0].strip() for line in catalog.stdout.splitlines()
                 if " (" in line and not line.startswith(" ")}
    if catalog.returncode != 0 or model not in available:
        raise ValueError(f"Gemini CLI 当前未列出型号：{model}")
    prompt, context_audit = prepare_stage_prompt(proj, stage, handoff)
    cid = call_id or uuid.uuid4().hex
    store = ledger or CallLedger(proj)
    managed = ledger is None
    if managed:
        store.begin(cid, {
            "task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
            "phase": "review", "attempt": attempt, "agent": "gemini",
            "model": model, "usage_profile": "gemini-cli-json-v1",
            "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        })
    started = time.monotonic()
    cancelled = False
    try:
        proc = run_task(
            [*command, "--model", model, "--approval-mode", "default",
             "--output-format", "json"],
            cwd=str(proj), env=env, input=prompt.encode("utf-8"), capture_output=True,
            timeout=timeout, cancel_event=cancel_event,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
        output = data.get("response") if isinstance(data, dict) else None
        if isinstance(output, str):
            output = bound_output.clean(output)
        ok = proc.returncode == 0 and isinstance(output, str) and bool(output.strip()) and not data.get("error")
        auth_required = isinstance(data, dict) and (data.get("error") or {}).get("code") == 41
        error = "" if ok else ("请先在终端运行 gemini 完成 Google 登录" if auth_required
                                else f"Gemini CLI 执行失败（退出码 {proc.returncode}）")
    except TaskCancelled as exc:
        cancelled = True
        output, ok, error = "", False, str(exc)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        output, ok, error = "", False, f"{type(exc).__name__}: {exc}"
    duration = round((time.monotonic() - started) * 1000)
    observations = [
        {"id": f"{cid}:{metric}", "metric": metric, "value": None,
         "quality": "unknown", "source": "gemini-cli-json"}
        for metric in ("input_tokens", "output_tokens")
    ]
    if managed:
        outcome = "interrupted" if cancelled else ("completed" if ok else "failed")
        store.finish(cid, outcome, duration, observations)
    return {"ok": ok, "cancelled": cancelled, "output": output or "", "error": error,
            "call_id": cid, "duration_ms": duration,
            "usage": {"input_tokens": None, "output_tokens": None},
            "requested_config": {"host": "gemini", "model": model},
            "applied_config": {"host": "gemini", "model": model,
                               "mode": "default_approval"},
            "observations": observations, "context_audit": context_audit}


def run_opencode_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    executable: str | None = None,
    timeout: int = 180,
    ledger: CallLedger | None = None,
    call_id: str | None = None,
    task_id: str | None = None,
    attempt: int = 1,
    cancel_event=None,
) -> dict:
    """Run one stage via OpenCode CLI (`--format json`) and record real metrics in CallLedger."""
    _check_cancel(cancel_event)
    exe = resolve_opencode_cli(executable)
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    model = stage["model"]
    effort = stage.get("effort") or "medium"
    requested_config = {"host": "opencode", "model": model, "effort": effort}
    managed_ledger = ledger is None
    external_call_id = call_id
    cid = call_id or uuid.uuid4().hex
    if not managed_ledger and not external_call_id:
        raise ValueError("external ledger requires an explicit call_id")
    prompt, context_audit = prepare_stage_prompt(proj, stage, handoff)
    try:
        switch = mss.build_switch_spec("opencode", "worker", model, effort)
    except Exception as exc:
        return {
            "ok": False,
            "output": "",
            "error": f"{type(exc).__name__}: {exc}",
            "call_id": cid if not managed_ledger else None,
            "usage": {"input_tokens": None, "output_tokens": None},
            "requested_config": dict(requested_config),
            "applied_config": None,
            "observations": [],
            "context_audit": context_audit,
        }
    applied_config = dict(requested_config, cli_args=list(switch["cli_args"]))

    ledger_store = ledger if not managed_ledger else CallLedger(ledger_root)
    if managed_ledger:
        ledger_store.begin(
            cid,
            {
                "task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
                "phase": "review",
                "attempt": attempt,
                "agent": "opencode",
                "model": model,
                "usage_profile": "opencode-step-finish-v1",
                "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            },
        )

    started = time.monotonic()
    observations: list[dict] = []
    text_chunks: list[str] = []
    usage_summary: dict = {"input_tokens": None, "output_tokens": None, "reasoning_tokens": None, "cache_read_tokens": None}
    proc = None
    cancelled = False
    try:
        proc = TaskProcess(
            [exe, "run", "--format", "json", *switch["cli_args"], prompt],
            cwd=str(proj),
            env=_opencode_proxy_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert proc.stdout is not None
        deadline = started + timeout if timeout > 0 else None
        lines = _read_lines(proc.stdout)
        while (line := _next_line(lines, deadline, "OpenCode stage", cancel_event)) is not None:
            _check_cancel(cancel_event)
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            etype = event.get("type")
            part = event.get("part") or {}
            if etype == "text" and isinstance(part.get("text"), str):
                text_chunks.append(part["text"])
            elif etype == "step_finish":
                imported = import_events([event], str(ledger_root), model)
                for row in imported:
                    observations.append({k: row[k] for k in ("id", "metric", "value", "quality", "source")})
                    if row["metric"] in usage_summary and row["value"] is not None:
                        usage_summary[row["metric"]] = (usage_summary[row["metric"]] or 0) + row["value"]
        # EOF only closes the output channel. The CLI may still be running.
        while True:
            _check_cancel(cancel_event)
            _ensure_deadline(deadline, "OpenCode stage")
            wait = None if deadline is None else max(0, deadline - time.monotonic())
            if cancel_event is not None:
                wait = .1 if wait is None else min(.1, wait)
            try:
                code = proc.wait(timeout=wait)
                _check_cancel(cancel_event)
                break
            except subprocess.TimeoutExpired:
                _ensure_deadline(deadline, "OpenCode stage")
    except BaseException as exc:
        cancelled = isinstance(exc, StageInterrupted) or (
            cancel_event is not None and cancel_event.is_set())
        if os.name == "nt" and getattr(proc, "stop_windows_tree", None):
            proc.stop_windows_tree()
        elif proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        dur_ms = round((time.monotonic() - started) * 1000)
        if managed_ledger:
            ledger_store.finish(cid, "interrupted" if cancelled else "failed", dur_ms, observations)
        return {
            "ok": False,
            "output": "".join(text_chunks),
            "error": f"{type(exc).__name__}: {exc}",
            "call_id": cid,
            "duration_ms": dur_ms,
            "cancelled": cancelled,
            "usage": usage_summary,
            "requested_config": dict(requested_config),
            "applied_config": dict(applied_config),
            "observations": observations,
            "context_audit": context_audit,
        }
    finally:
        if proc is not None and proc.stdout is not None:
            proc.stdout.close()

    dur_ms = round((time.monotonic() - started) * 1000)
    ok = code == 0 and bool("".join(text_chunks).strip())
    if managed_ledger:
        ledger_store.finish(cid, "completed" if ok else "failed", dur_ms, observations)
    output_text = "".join(text_chunks).strip()
    return {
        "ok": ok,
        "output": output_text,
        "error": "" if ok else f"opencode exit={code}",
        "call_id": cid,
        "duration_ms": dur_ms,
        "cancelled": cancelled,
        "usage": usage_summary,
        "requested_config": dict(requested_config),
        "applied_config": dict(applied_config),
        "observations": observations,
        "context_audit": context_audit,
    }


def _classify_workbuddy_result(stop_reason: str | None, meta: dict | None, chunks: list[str]) -> tuple[bool, str]:
    """Classify WorkBuddy ACP stopReason and _meta into (ok, error_message)."""
    if stop_reason == "refusal":
        details = (meta or {}).get("codebuddy.ai/errorMessage")
        raw_details = details
        if isinstance(details, str):
            original = details
            try:
                details = json.loads(details)
            except ValueError:
                details = {
                    "message": original,
                    "category": "auth" if "authentication required" in original.casefold() else None,
                }
        detail_text = json.dumps(details, ensure_ascii=False, default=str) if details is not None else ""
        is_auth = (
            (isinstance(details, dict) and (
                details.get("category") == "auth"
                or (isinstance(details.get("data"), dict) and details["data"].get("category") == "auth")
            ))
            or "authentication required" in detail_text.casefold()
        )
        if is_auth:
            return False, "WorkBuddy 未登录：请打开 WorkBuddy 桌面端登录后重试"
        reason = json.dumps(raw_details, ensure_ascii=False, default=str) if raw_details is not None else "无 errorMessage"
        return False, f"WorkBuddy ACP 拒绝执行 (stopReason=refusal, reason={reason})"
    ok = stop_reason == "end_turn" and bool("".join(chunks).strip())
    err = "" if ok else f"WorkBuddy ACP 未完成 (stopReason={stop_reason})"
    return ok, err


class WorkbuddyGatewayError(RuntimeError):
    """Raised when the WorkBuddy prewarm Gateway cannot be discovered or connected."""


def _find_prewarm_pids() -> set[int]:
    """Return PIDs of running WorkBuddy/codebuddy processes launched with --prewarm."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '--prewarm' -and ($_.Name -match 'WorkBuddy|codebuddy|node') } | Select-Object -ExpandProperty ProcessId",
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    pids: set[int] = set()
    for line in (res.stdout or "").splitlines():
        line = line.strip()
        if line.isdigit():
            pids.add(int(line))
    return pids


def _listening_ports_for_pids(pids: set[int]) -> list[int]:
    """Return sorted unique 127.0.0.1/0.0.0.0 LISTENING TCP ports owned by `pids`."""
    if not pids:
        return []
    res = subprocess.run(
        ["netstat", "-ano", "-p", "TCP"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    ports: list[int] = []
    for line in (res.stdout or "").splitlines():
        if "LISTENING" not in line:
            continue
        parts = line.split()
        if len(parts) < 5 or not parts[-1].isdigit():
            continue
        if int(parts[-1]) not in pids:
            continue
        match = re.search(r":(\d+)$", parts[1])
        if match:
            port = int(match.group(1))
            if port not in ports:
                ports.append(port)
    return ports


def discover_gateway(gateway_port: int | None = None, password: str | None = None) -> tuple[str, str]:
    """Discover a live WorkBuddy prewarm Gateway `(base_url, password)` or raise WorkbuddyGatewayError."""
    pw = password if password is not None else os.environ.get("CODEBUDDY_GATEWAY_PASSWORD", "")
    if not pw:
        raise WorkbuddyGatewayError("Gateway 未就绪：缺少 CODEBUDDY_GATEWAY_PASSWORD 环境变量")
    if gateway_port is not None:
        candidates = [int(gateway_port)]
    else:
        candidates = _listening_ports_for_pids(_find_prewarm_pids())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in candidates:
        base_url = f"http://127.0.0.1:{port}"
        req = urllib.request.Request(
            f"{base_url}/api/v1/health",
            headers={"Authorization": f"Bearer {pw}", "X-CodeBuddy-Request": "1"},
            method="GET",
        )
        try:
            with opener.open(req, timeout=2.0) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    if isinstance(data, dict) and (
                        data.get("status") == "ok"
                        or (isinstance(data.get("data"), dict) and data["data"].get("status") == "ok")
                    ):
                        return base_url, pw
        except (OSError, ValueError, urllib.error.URLError):
            continue
    raise WorkbuddyGatewayError("Gateway 未就绪：未发现可用的 WorkBuddy prewarm 端口")


class _GatewayReader(io.RawIOBase):
    """Wait between socket reads without timing out a partially buffered HTTP line."""
    def __init__(self, raw, cancel_event, deadline):
        self.raw = raw
        self.cancel_event = cancel_event
        self.deadline = deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        while True:
            _check_cancel(self.cancel_event)
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("WorkBuddy Gateway request timed out")
            wait = min(.1, remaining) if self.cancel_event is not None else remaining
            if select.select([self.raw], [], [], wait)[0]:
                return self.raw.readinto(buffer)

    def close(self):
        self.raw.close()
        super().close()


class WorkbuddyGatewayAcp:
    """HTTP + SSE client for WorkBuddy prewarm Gateway `/api/v1/acp`."""

    def __init__(self, base_url: str, password: str, *, opener=None, cancel_event=None):
        self.base_url = base_url.rstrip("/")
        self.password = password
        # Direct HTTP uses HTTPConnection below. Constructing an unused HTTPS
        # handler here can consume the entire pre-prompt deadline on Windows.
        self._local_http = opener is None and self.base_url.startswith("http://")
        self.opener = opener
        if not self._local_http and opener is None:
            self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.cancel_event = cancel_event
        self.connection_id: str | None = None
        self.session_token: str | None = None
        self.chunks: list[str] = []
        self.rpc_diagnostics: dict = {}
        self.wire_remaining = None
        self.output_budget = None

    def _read_response(self, resp, *, line=False):
        read = resp.readline if line else resp.read
        if self.wire_remaining is None:
            return read()
        block = read(self.wire_remaining + 1)
        self.wire_remaining -= len(block)
        if self.wire_remaining < 0:
            self.output_budget.reason = "output_limit"
            raise StageInterrupted("网关响应达到上限")
        return block

    @contextmanager
    def _open(self, req, timeout, *, cleanup=False):
        cancel = None if cleanup else self.cancel_event
        _check_cancel(cancel)
        if not self._local_http:
            with self.opener.open(req, timeout=timeout) as response:
                yield response
            return
        url = urllib.parse.urlsplit(req.full_url)
        deadline = time.monotonic() + timeout
        def response_reader(sock, **options):
            response = http.client.HTTPResponse(sock, **options)
            # Install the raw-reader boundary before HTTPResponse.begin() reads headers.
            response.fp = io.BufferedReader(_GatewayReader(response.fp.detach(), cancel, deadline))
            return response

        with closing(http.client.HTTPConnection(url.hostname, url.port, timeout=timeout)) as conn:
            conn.response_class = response_reader
            conn.request(req.get_method(), req.selector, req.data, dict(req.header_items()))
            with conn.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise urllib.error.HTTPError(req.full_url, response.status, response.reason,
                                                 response.headers, None)
                yield response

    def _headers(self, extra: dict | None = None) -> dict[str, str]:
        hdrs = {
            "X-CodeBuddy-Request": "1",
            "Authorization": f"Bearer {self.password}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
        }
        if self.connection_id:
            hdrs["acp-connection-id"] = self.connection_id
        if self.session_token:
            hdrs["acp-session-token"] = self.session_token
        if extra:
            hdrs.update(extra)
        return hdrs

    def status(self, timeout: float = 5.0, *, deadline: float | None = None) -> dict:
        effective = _bounded_timeout(deadline, timeout, "WorkBuddy Gateway status")
        req = urllib.request.Request(f"{self.base_url}/api/v1/status", headers=self._headers(), method="GET")
        with self._open(req, effective) as resp:
            return json.loads(self._read_response(resp).decode("utf-8", errors="replace"))

    def wait_until_idle(self, timeout: float = 15.0, *, deadline: float | None = None) -> None:
        """Wait for an idle Gateway, but never proceed while it is still busy."""
        end = time.monotonic() + max(0.0, timeout)
        if deadline is not None:
            end = min(end, deadline)
        last_status: dict | None = None
        last_error: Exception | None = None
        while time.monotonic() < end:
            _check_cancel(self.cancel_event)
            try:
                st = self.status(timeout=min(5.0, max(0.05, end - time.monotonic())), deadline=end)
            except StageInterrupted:
                raise
            except Exception as exc:  # retry until the bounded wait expires
                last_error = exc
                st = None
            if isinstance(st, dict):
                if "busy" not in st and isinstance(st.get("data"), dict):
                    st = st["data"]
                last_status = st
                last_error = None
                if st.get("busy") is False and st.get("runStatus") != "tool_executing":
                    return
            time.sleep(min(0.25, max(0.0, end - time.monotonic())))
        if last_status is not None and (last_status.get("busy") or last_status.get("runStatus") == "tool_executing"):
            raise WorkbuddyGatewayError("Gateway 会话忙，请稍后重试")
        if last_error is not None:
            detail = str(last_error).strip() or type(last_error).__name__
            raise WorkbuddyGatewayError(f"Gateway 状态不可读：{detail}")
        raise WorkbuddyGatewayError("Gateway 会话忙，请稍后重试")

    def connect(self, timeout: float = 10.0, *, deadline: float | None = None) -> dict:
        effective = _bounded_timeout(deadline, timeout, "WorkBuddy Gateway connect")
        req = urllib.request.Request(
            f"{self.base_url}/api/v1/acp/connect",
            data=b"{}",
            headers=self._headers(),
            method="POST",
        )
        with self._open(req, effective) as resp:
            data = json.loads(self._read_response(resp).decode("utf-8", errors="replace"))
        self.connection_id = data.get("connectionId")
        self.session_token = data.get("sessionToken")
        if not self.connection_id or not self.session_token:
            raise WorkbuddyGatewayError("Gateway /api/v1/acp/connect 未返回 connectionId/sessionToken")
        return data

    def rpc(self, method: str, params: dict, req_id: int, timeout: float = 180.0,
            *, deadline: float | None = None) -> dict:
        self.rpc_diagnostics = {"response_opened": False, "sse": False, "lines_received": 0,
                                "json_messages": 0, "rpc_response_received": False}
        effective = _bounded_timeout(deadline, timeout, f"WorkBuddy Gateway {method}")
        payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/v1/acp",
            data=payload,
            headers=self._headers(),
            method="POST",
        )
        with self._open(req, effective) as resp:
            self.rpc_diagnostics["response_opened"] = True
            ctype = (resp.headers.get("Content-Type") or "").lower()
            self.rpc_diagnostics["sse"] = "text/event-stream" in ctype
            if "application/json" in ctype and "text/event-stream" not in ctype:
                msg = json.loads(self._read_response(resp).decode("utf-8", errors="replace"))
                self.rpc_diagnostics["rpc_response_received"] = True
                if msg.get("error"):
                    raise RuntimeError(f"WorkBuddy Gateway ACP error: {msg['error']}")
                return msg.get("result") or {}
            while True:
                _check_cancel(self.cancel_event)
                _ensure_deadline(deadline, f"WorkBuddy Gateway {method}")
                raw_line = self._read_response(resp, line=True)
                if not raw_line:
                    break
                self.rpc_diagnostics["lines_received"] += 1
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body:
                    continue
                try:
                    msg = json.loads(body)
                except ValueError:
                    continue
                self.rpc_diagnostics["json_messages"] += 1
                if msg.get("method") == "session/update":
                    upd = (msg.get("params") or {}).get("update") or {}
                    if upd.get("sessionUpdate") == "agent_message_chunk":
                        content = upd.get("content") or {}
                        if content.get("type") == "text" and isinstance(content.get("text"), str):
                            self.chunks.append(content["text"])
                if msg.get("id") == req_id:
                    self.rpc_diagnostics["rpc_response_received"] = True
                    if msg.get("error"):
                        raise RuntimeError(f"WorkBuddy Gateway ACP error: {msg['error']}")
                    return msg.get("result") or {}
        raise RuntimeError(f"WorkBuddy Gateway SSE 未返回 id={req_id} 响应")

    def initialize(self, *, deadline: float | None = None) -> dict:
        return self.rpc(
            "initialize",
            {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "personal-workbench", "version": "3.1"}},
            1,
            deadline=deadline,
        )

    def new_session(self, cwd: str, *, deadline: float | None = None) -> str:
        res = self.rpc("session/new", {"cwd": cwd, "mcpServers": []}, 2, deadline=deadline)
        sid = res.get("sessionId")
        if not sid:
            raise RuntimeError("WorkBuddy Gateway ACP 未返回 sessionId")
        return sid

    def set_config(self, session_id: str, config_id: str, value: str, req_id: int,
                   *, deadline: float | None = None) -> dict:
        return self.rpc(
            "session/set_config_option",
            {"sessionId": session_id, "configId": config_id, "value": value},
            req_id,
            deadline=deadline,
        )

    def prompt(self, session_id: str, text: str, timeout: float = 180.0,
               *, deadline: float | None = None) -> dict:
        try:
            return self.rpc(
                "session/prompt",
                {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
                5,
                timeout=timeout,
                deadline=deadline,
            )
        except (StageInterrupted, TimeoutError):
            payload = {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session_id}}
            req = urllib.request.Request(f"{self.base_url}/api/v1/acp", data=json.dumps(payload).encode(),
                                         headers=self._headers(), method="POST")
            try:
                with self._open(req, .4, cleanup=True):
                    pass
            except (OSError, http.client.HTTPException):
                pass
            raise

    def close(self) -> None:
        if not self.connection_id:
            return
        req = urllib.request.Request(
            f"{self.base_url}/api/v1/acp",
            headers=self._headers({"Acp-Connection-Id": self.connection_id}),
            method="DELETE",
        )
        try:
            timeout = .4 if self.cancel_event is not None and self.cancel_event.is_set() else 3.0
            with self._open(req, timeout, cleanup=True):
                pass
        except Exception:
            pass
        finally:
            self.connection_id = None
            self.session_token = None


def run_workbuddy_gateway_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    timeout: int = 180,
    gateway_port: int | None = None,
    password: str | None = None,
    ledger: CallLedger | None = None,
    call_id: str | None = None,
    task_id: str | None = None,
    attempt: int = 1,
    cancel_event=None,
) -> dict:
    """Run one stage via logged-in WorkBuddy prewarm Gateway `/api/v1/acp` and record CallLedger."""
    _check_cancel(cancel_event)
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    model = stage["model"]
    effort = stage.get("effort") or "medium"
    prompt, context_audit = prepare_stage_prompt(proj, stage, handoff)
    requested_config = {"host": "workbuddy", "model": model, "effort": effort}
    managed_ledger = ledger is None
    cid = call_id or uuid.uuid4().hex
    if not managed_ledger and not call_id:
        raise ValueError("external ledger requires an explicit call_id")

    base_url, pw = discover_gateway(gateway_port=gateway_port, password=password)

    ledger_store = ledger if not managed_ledger else CallLedger(ledger_root)
    if managed_ledger:
        ledger_store.begin(
            cid,
            {
                "task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
                "phase": "review",
                "attempt": attempt,
                "agent": "workbuddy",
                "model": model,
                "usage_profile": "workbuddy-gateway-acp-v1",
                "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            },
        )

    started = time.monotonic()
    total_timeout = float(timeout) if timeout > 0 else 180.0
    deadline = started + total_timeout if timeout > 0 else None
    client = WorkbuddyGatewayAcp(base_url, pw, cancel_event=cancel_event)
    ok = False
    err = ""
    prompt_sent = False
    result_unknown = False
    cancelled = False
    ledger_finished = False
    phase = "idle"
    exception_type = None
    applied_config: dict = {"host": "workbuddy", "model": None, "effort": None}
    obs = [
        {"id": f"{cid}:input", "metric": "input_tokens", "value": None, "quality": "unknown", "source": "workbuddy-gateway-acp"},
        {"id": f"{cid}:output", "metric": "output_tokens", "value": None, "quality": "unknown", "source": "workbuddy-gateway-acp"},
    ]
    try:
        _check_cancel(cancel_event)
        wait_budget = _bounded_timeout(deadline, min(15.0, total_timeout), "WorkBuddy Gateway idle wait")
        client.wait_until_idle(timeout=wait_budget, deadline=deadline)
        _check_cancel(cancel_event)
        phase = "connect"
        _ensure_deadline(deadline, "WorkBuddy Gateway connect")
        client.connect(deadline=deadline)
        _check_cancel(cancel_event)
        phase = "initialize"
        _ensure_deadline(deadline, "WorkBuddy Gateway initialize")
        client.initialize(deadline=deadline)
        _check_cancel(cancel_event)
        phase = "new_session"
        _ensure_deadline(deadline, "WorkBuddy Gateway session/new")
        session_id = client.new_session(str(proj), deadline=deadline)
        _check_cancel(cancel_event)
        phase = "config"
        _ensure_deadline(deadline, "WorkBuddy Gateway set model")
        client.set_config(session_id, "model", model, 3, deadline=deadline)
        applied_config["model"] = model
        native_thought_level = mss.workbuddy_thought_level(effort)
        _ensure_deadline(deadline, "WorkBuddy Gateway set thought_level")
        client.set_config(session_id, "thought_level", native_thought_level, 4, deadline=deadline)
        applied_config["effort"] = effort
        applied_config["native_thought_level"] = native_thought_level
        _check_cancel(cancel_event)
        phase = "prompt"
        prompt_sent = True
        prompt_res = client.prompt(
            session_id,
            prompt,
            timeout=_bounded_timeout(deadline, total_timeout, "WorkBuddy Gateway prompt"),
            deadline=deadline,
        )
        ok, err = _classify_workbuddy_result(prompt_res.get("stopReason"), prompt_res.get("_meta"), client.chunks)
    except BaseException as exc:
        exception_type = type(exc).__name__
        ok = False
        err = f"{type(exc).__name__}: {exc}"
        cancelled = isinstance(exc, StageInterrupted) or (
            cancel_event is not None and cancel_event.is_set())
        if cancelled:
            dur_ms = round((time.monotonic() - started) * 1000)
            if managed_ledger:
                ledger_store.finish(cid, "interrupted", dur_ms, obs)
                ledger_finished = True
            raise
        if prompt_sent:
            # The prompt may already have run. Replaying it on another transport
            # could execute the stage twice, so report an unknown outcome instead.
            result_unknown = True
        elif phase in ("idle", "connect", "initialize", "new_session"):
            # Nothing was sent yet; any failure in these phases may fall back to stdio.
            dur_ms = round((time.monotonic() - started) * 1000)
            if managed_ledger:
                ledger_store.finish(cid, "failed", dur_ms, obs)
                ledger_finished = True
            if isinstance(exc, (WorkbuddyGatewayError, urllib.error.URLError, OSError)):
                raise
            raise WorkbuddyGatewayError(
                f"Gateway {phase} 失败：{type(exc).__name__}: {exc}"
            ) from exc
    finally:
        client.close()

    dur_ms = round((time.monotonic() - started) * 1000)
    if not ledger_finished and managed_ledger:
        ledger_store.finish(cid, "completed" if ok else "failed", dur_ms, obs)
    return {
        "ok": ok,
        "output": "".join(client.chunks).strip(),
        "error": err,
        "call_id": cid,
        "duration_ms": dur_ms,
        "cancelled": cancelled,
        "usage": {"input_tokens": None, "output_tokens": None, "note": "WorkBuddy Gateway ACP native tokens unknown"},
        "transport": "gateway",
        "gateway_fallback_reason": "",
        "prompt_sent": prompt_sent,
        "result_unknown": result_unknown,
        "diagnostics": {
            "exception_type": exception_type,
            "phase": phase,
            "message_chunks": len(client.chunks),
            "deadline_exceeded": deadline is not None and time.monotonic() >= deadline,
            "rpc": dict(getattr(client, "rpc_diagnostics", {})),
        },
        "requested_config": dict(requested_config),
        "applied_config": dict(applied_config),
        "observations": obs,
        "context_audit": context_audit,
    }


def run_workbuddy_job_stage(*args, **kwargs) -> dict:
    from workbuddy_jobs import run_workbuddy_job_stage as run_job
    return run_job(*args, **kwargs)


def run_workbuddy_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    wb_home: str = DEFAULT_WB_HOME,
    wb_profile: str = DEFAULT_WB_PROFILE,
    timeout: int = 180,
    gateway_port: int | None = None,
    ledger: CallLedger | None = None,
    call_id: str | None = None,
    task_id: str | None = None,
    attempt: int = 1,
    cancel_event=None,
) -> dict:
    """Prefer logged-in WorkBuddy Gateway ACP; fall back to native pipe, then stdio."""
    try:
        result = run_workbuddy_gateway_stage(
            project_root,
            stage,
            handoff,
            ledger_project=ledger_project,
            timeout=timeout,
            gateway_port=gateway_port,
            ledger=ledger,
            call_id=call_id,
            task_id=task_id,
            attempt=attempt,
            cancel_event=cancel_event,
        )
    except (WorkbuddyGatewayError, urllib.error.URLError, OSError) as gw_exc:
        reason = str(gw_exc).strip() or type(gw_exc).__name__
        return run_workbuddy_fallback(
            project_root, stage, handoff, reason=reason, ledger_project=ledger_project,
            wb_home=wb_home, wb_profile=wb_profile, timeout=timeout, ledger=ledger,
            call_id=call_id, task_id=task_id, attempt=attempt, cancel_event=cancel_event,
        )
    result["transport"] = "gateway"
    result.setdefault("gateway_fallback_reason", "")
    return result


def run_workbuddy_fallback(
    project_root, stage, handoff, *, reason, wb_home, wb_profile, ledger=None,
    ledger_project=None, timeout=180, call_id=None, task_id=None, attempt=1, cancel_event=None,
):
    """Continue a pre-prompt gateway failure on the selected project's native transports."""
    # The named-pipe bridge is created by the already-logged-in desktop
    # host, so it carries credentials without any external password.
    _check_cancel(cancel_event)
    try:
        import workbuddy_native_stage as wns
    except ImportError:
        wns = None
    if wns is not None and wns.available(wb_home, wb_profile):
        try:
            native = wns.run_workbuddy_native_stage(
                project_root,
                stage,
                handoff,
                ledger_project=ledger_project,
                timeout=timeout,
                ledger=ledger,
                call_id=call_id,
                task_id=task_id,
                attempt=attempt,
                cancel_event=cancel_event,
                home=wb_home,
                profile=wb_profile,
            )
        except StageInterrupted:
            raise
        except Exception as exc:
            # A native call may already have sent the prompt before bookkeeping failed.
            return dict(ok=False, output="", error=f"原生管道结果未知：{type(exc).__name__}",
                        result_unknown=True, transport="native_pipe", gateway_fallback_reason=reason)
        note = f"[Gateway降级→原生管道: {reason}]"
        if native.get("ok"):
            output = str(native.get("output") or "")
            native["output"] = f"{output}\n\n{note}".strip()
        else:
            error = str(native.get("error") or "")
            native["error"] = f"{error} {note}".strip()
        native["gateway_fallback_reason"] = reason
        return native
    _check_cancel(cancel_event)
    fallback = run_workbuddy_acp_stage(
        project_root,
        stage,
        handoff,
        ledger_project=ledger_project,
        wb_home=wb_home,
        wb_profile=wb_profile,
        timeout=timeout,
        ledger=ledger,
        call_id=call_id,
        task_id=task_id,
        attempt=attempt,
        cancel_event=cancel_event,
    )
    note = f"[Gateway降级: {reason}]"
    if fallback.get("ok"):
        output = str(fallback.get("output") or "")
        fallback["output"] = f"{output}\n\n{note}".strip()
    else:
        error = str(fallback.get("error") or "")
        fallback["error"] = f"{error} {note}".strip()
    fallback["gateway_fallback_reason"] = reason
    fallback["transport"] = "stdio_fallback"
    return fallback


def run_workbuddy_acp_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    wb_home: str = DEFAULT_WB_HOME,
    wb_profile: str = DEFAULT_WB_PROFILE,
    timeout: int = 180,
    ledger: CallLedger | None = None,
    call_id: str | None = None,
    task_id: str | None = None,
    attempt: int = 1,
    cancel_event=None,
) -> dict:
    """Run one stage via standalone WorkBuddy ACP JSON-RPC and record honest metrics in CallLedger."""
    _check_cancel(cancel_event)
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    from workbuddy_executor import installation_layout
    layout = installation_layout(wb_home)
    exe, cli = layout.executable, layout.cli
    profile = Path(wb_profile).resolve(strict=True)

    model = stage["model"]
    effort = stage.get("effort") or "medium"
    prompt, context_audit = prepare_stage_prompt(proj, stage, handoff)
    requested_config = {"host": "workbuddy", "model": model, "effort": effort}
    managed_ledger = ledger is None
    cid = call_id or uuid.uuid4().hex
    if not managed_ledger and not call_id:
        raise ValueError("external ledger requires an explicit call_id")
    try:
        native_thought_level = mss.workbuddy_thought_level(effort)
    except Exception as exc:
        return {
            "ok": False,
            "output": "",
            "error": f"{type(exc).__name__}: {exc}",
            "call_id": cid if not managed_ledger else None,
            "usage": {"input_tokens": None, "output_tokens": None},
            "transport": "stdio",
            "gateway_fallback_reason": "",
            "requested_config": dict(requested_config),
            "applied_config": {"host": "workbuddy", "model": model, "effort": None},
            "observations": [],
            "context_audit": context_audit,
        }

    ledger_store = ledger if not managed_ledger else CallLedger(ledger_root)
    if managed_ledger:
        ledger_store.begin(
            cid,
            {
                "task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
                "phase": "review",
                "attempt": attempt,
                "agent": "workbuddy",
                "model": model,
                "usage_profile": "workbuddy-acp-v1",
                "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            },
        )

    pre = mss.discover_workbuddy_models(str(profile), None)
    env = {
        k: v for k, v in os.environ.items()
        if not any(tok in k.upper() for tok in ("TOKEN", "SECRET", "API_KEY", "ELECTRON", "NODE_"))
    }
    env.update({
        "CODEBUDDY_CONFIG_DIR": str(profile),
        "WORKBUDDY_CONFIG_DIR": str(profile),
        "ELECTRON_RUN_AS_NODE": "1",
        "CODEBUDDY_FORCE_LITE_WB_BUNDLE": "1",
        "CODEBUDDY_DISABLE_COMPILE_CACHE": "1",
        "DISABLE_TELEMETRY": "1",
        "CODEBUDDY_DISABLE_IDE": "1",
        "SERVER__PORT": "0",
        "SERVER__HOST": "127.0.0.1",
    })
    if pre.get("acc_product_config_path"):
        env["ACC_PRODUCT_CONFIG_PATH"] = pre["acc_product_config_path"]

    args = [
        str(exe), str(cli), "--serve", "--acp", "--no-session-persistence",
        "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
    ]

    started = time.monotonic()
    chunks: list[str] = []
    applied_config: dict = {"host": "workbuddy", "model": None, "effort": None}
    proc = None
    cancelled = False
    try:
        from task_policy import active_attempt
        proc = TaskProcess(
            args,
            task_attempt=active_attempt(),
            cwd=str(proj),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert proc.stdin is not None and proc.stdout is not None
        deadline = started + timeout if timeout > 0 else None
        lines = _read_lines(proc.stdout, budget=active_attempt())

        def _rpc(req_id: int, method: str, params: dict) -> dict:
            _check_cancel(cancel_event)
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            while True:
                _check_cancel(cancel_event)
                line = _next_line(lines, deadline, f"WorkBuddy ACP {method}", cancel_event)
                if line is None:
                    raise RuntimeError("WorkBuddy ACP closed unexpectedly")
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("method") == "session/update":
                    upd = (msg.get("params") or {}).get("update") or {}
                    if upd.get("sessionUpdate") == "agent_message_chunk":
                        content = upd.get("content") or {}
                        if content.get("type") == "text" and isinstance(content.get("text"), str):
                            chunks.append(content["text"])
                if msg.get("id") == req_id:
                    if "error" in msg and msg["error"]:
                        raise RuntimeError(f"WorkBuddy ACP error: {msg['error']}")
                    return msg.get("result") or {}

        _rpc(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}, "clientInfo": {"name": "personal-workbench", "version": "3.1"}})
        sess = _rpc(2, "session/new", {"cwd": str(proj), "mcpServers": []})
        session_id = sess.get("sessionId")
        if not session_id:
            raise RuntimeError("WorkBuddy ACP did not return sessionId")
        _rpc(3, "session/set_config_option", {"sessionId": session_id, "configId": "model", "value": model})
        applied_config["model"] = model
        _rpc(4, "session/set_config_option", {"sessionId": session_id, "configId": "thought_level", "value": native_thought_level})
        applied_config["effort"] = effort
        applied_config["native_thought_level"] = native_thought_level
        prompt_res = _rpc(5, "session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]})
        ok, err = _classify_workbuddy_result(prompt_res.get("stopReason"), prompt_res.get("_meta"), chunks)
    except BaseException as exc:
        ok = False
        err = f"{type(exc).__name__}: {exc}"
        cancelled = isinstance(exc, StageInterrupted) or (
            cancel_event is not None and cancel_event.is_set())
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                proc.kill()

    dur_ms = round((time.monotonic() - started) * 1000)
    # WorkBuddy ACP does not expose native token counts -> record honestly as unknown
    obs = [
        {"id": f"{cid}:input", "metric": "input_tokens", "value": None, "quality": "unknown", "source": "workbuddy-acp"},
        {"id": f"{cid}:output", "metric": "output_tokens", "value": None, "quality": "unknown", "source": "workbuddy-acp"},
    ]
    outcome = "interrupted" if cancelled else ("completed" if ok else "failed")
    if managed_ledger:
        ledger_store.finish(cid, outcome, dur_ms, obs)
    return {
        "ok": ok,
        "output": "".join(chunks).strip(),
        "error": err,
        "call_id": cid,
        "duration_ms": dur_ms,
        "cancelled": cancelled,
        "usage": {"input_tokens": None, "output_tokens": None, "note": "WorkBuddy ACP native tokens unknown"},
        "transport": "stdio",
        "gateway_fallback_reason": "",
        "requested_config": dict(requested_config),
        "applied_config": dict(applied_config),
        "observations": obs,
        "context_audit": context_audit,
    }


def run_codex_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    timeout: int = 180,
    ledger: CallLedger | None = None,
    call_id: str | None = None,
    task_id: str | None = None,
    attempt: int = 1,
    cancel_event=None,
) -> dict:
    """Run one stage via Codex CLI with workspace writes and CallLedger recording."""
    _check_cancel(cancel_event)
    from workbench_health import guard_codex
    guard_codex()
    exe = shutil.which("codex")
    if not exe:
        raise FileNotFoundError("codex CLI not found on PATH")
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    model = stage["model"]
    effort = stage.get("effort", "low")
    prompt, context_audit = prepare_stage_prompt(proj, stage, handoff)
    requested_config = {"host": "codex", "model": model, "effort": effort}
    managed_ledger = ledger is None
    cid = call_id or uuid.uuid4().hex
    if not managed_ledger and not call_id:
        raise ValueError("external ledger requires an explicit call_id")

    ledger_store = ledger if not managed_ledger else CallLedger(ledger_root)
    if managed_ledger:
        ledger_store.begin(
            cid,
            {
                "task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
                "phase": "review",
                "attempt": attempt,
                "agent": "codex",
                "model": model,
                "usage_profile": "codex-cli-exec-v1",
                "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            },
        )

    started = time.monotonic()
    cmd = [
        exe,
        "exec",
        "--skip-git-repo-check",
        "-s",
        "workspace-write",
        "-C",
        str(proj),
        "-m",
        model,
        "-c",
        "mcp_servers={}",
        "-c",
        f'model_reasoning_effort="{effort}"',
        "-",
    ]
    cancelled = False
    try:
        # Legacy cancellable calls use a non-positive timeout for no deadline.
        deadline_seconds = None if cancel_event is not None and timeout is not None and timeout <= 0 else timeout
        proc = run_task(
            cmd, env=_opencode_proxy_env(), input=prompt, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=deadline_seconds,
            cancel_event=cancel_event, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        ok = proc.returncode == 0 and bool(out)
        err = "" if ok else (proc.stderr or f"codex exit={proc.returncode}")[:400]
    except BaseException as exc:
        cancelled = isinstance(exc, StageInterrupted) or (
            cancel_event is not None and cancel_event.is_set())
        out, ok, err = "", False, f"{type(exc).__name__}: {exc}"

    dur_ms = round((time.monotonic() - started) * 1000)
    obs = [
        {"id": f"{cid}:input", "metric": "input_tokens", "value": None, "quality": "unknown", "source": "codex-cli-exec"},
        {"id": f"{cid}:output", "metric": "output_tokens", "value": None, "quality": "unknown", "source": "codex-cli-exec"},
    ]
    outcome = "interrupted" if cancelled else ("completed" if ok else "failed")
    if managed_ledger:
        ledger_store.finish(cid, outcome, dur_ms, obs)
    return {
        "ok": ok,
        "output": out,
        "error": err,
        "call_id": cid,
        "duration_ms": dur_ms,
        "cancelled": cancelled,
        "usage": {"input_tokens": None, "output_tokens": None, "note": "codex plain exec stdout tokens unknown"},
        "requested_config": dict(requested_config),
        "applied_config": dict(requested_config),
        "observations": obs,
        "context_audit": context_audit,
    }
