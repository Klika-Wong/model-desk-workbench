"""Last-resort WorkBuddy fallback via the verified named-pipe native host bridge.

The lease is created by the already-logged-in desktop WorkBuddy process, so no
password, token, or environment credential is supplied by this caller.
"""
import hashlib
import time
import uuid
from pathlib import Path

from call_ledger import CallLedger
import workbuddy_executor as wb
import workbuddy_host_bridge as host


DEFAULT_HOME = ""
DEFAULT_PROFILE = str(Path.home() / ".workbuddy")


def available(home=DEFAULT_HOME, profile=DEFAULT_PROFILE) -> bool:
    """Read-only check: installed identity plus exactly one verified control pipe."""
    try:
        info = wb.installation(home)
        prefix = host.profile_prefix(profile)
        import os
        channels = [n for n in os.listdir("\\\\.\\pipe\\") if n.startswith(prefix + "control-")]
        return len(channels) == 1 and info.get("product_name") == "WorkBuddy"
    except Exception:
        return False


def run_workbuddy_native_stage(project_root, stage, handoff, *, ledger_project=None,
                               timeout=180, ledger=None, call_id=None, task_id=None,
                               attempt=1, cancel_event=None, home=DEFAULT_HOME,
                               profile=DEFAULT_PROFILE, writable=None, readonly=None):
    """Run one stage in a task-owned native session created by the desktop host."""
    from stage_executors import StageInterrupted, _check_cancel
    _check_cancel(cancel_event)
    root = Path(project_root).resolve(strict=True)
    cid = call_id or uuid.uuid4().hex
    started = time.monotonic()
    deadline = started + timeout if timeout > 0 else None
    info = wb.installation(home)
    model = stage["model"]
    effort = stage.get("effort") or "medium"

    # Same strength mapping the other transports use; never fake an unsupported tier.
    import model_strength_switch as mss
    thought = mss.workbuddy_thought_level(effort)

    prompt = stage.get("prompt") or ""
    if handoff:
        import stage_executors as se
        prompt = se._stage_prompt(stage, handoff)

    store = ledger or CallLedger(ledger_project or root)
    managed = ledger is None
    if managed:
        store.begin(cid, {
            "task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
            "phase": "review", "attempt": attempt, "agent": "workbuddy",
            "model": model, "usage_profile": "workbuddy-native-pipe-v1",
            "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        })

    client = None
    ok = False
    output = ""
    error = ""
    phase = "lease"
    cancelled = False
    prompt_sent = False
    result_unknown = False
    exception_type = None
    lease_info = {}
    observations = [
        {"id": f"{cid}:input", "metric": "input_tokens", "value": None,
         "quality": "unknown", "source": "workbuddy-native-pipe"},
        {"id": f"{cid}:output", "metric": "output_tokens", "value": None,
         "quality": "unknown", "source": "workbuddy-native-pipe"},
    ]

    def on_lease(event):
        lease_info.update({k: v for k, v in event.items() if k != "session_id"})

    from task_policy import active_attempt
    budget = active_attempt()
    left = budget.remaining if budget else None

    def remaining():
        _check_cancel(cancel_event)
        if deadline is not None and time.monotonic() >= deadline:
            if budget:
                budget.reason = "timeout"
            raise TimeoutError("native session timed out")
        if deadline is None:
            return 180.0
        return max(0.001, deadline - time.monotonic())

    tool_job = None
    w_list = list(writable if writable is not None else (stage.get("writable_files") or []))
    r_list = list(readonly if readonly is not None else (stage.get("readonly_files") or []))
    if w_list or r_list:
        import workbuddy_tools
        job_dir = root / ".model-desk" / "runs" / cid
        tool_job = workbuddy_tools.prepare(job_dir, root, cid, w_list, r_list)

    try:
        client = host.create_client(info, root, profile, model, tool_job=tool_job, on_lease=on_lease)
        phase = "initialize"
        client.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {},
            "clientInfo": {"name": "personal-workbench", "version": "3.1"},
        }, timeout=remaining())
        phase = "new_session"
        created = client.request("session/new", {"cwd": str(root), "mcpServers": client.mcp_servers},
                                 timeout=remaining())
        sid = created.get("sessionId")
        if not sid:
            raise wb.ProtocolError("native session/new missing sessionId")
        client.session_id = sid
        phase = "config"
        client.request("session/set_config_option",
                       {"sessionId": sid, "configId": "model", "value": model},
                       timeout=remaining())
        client.request("session/set_config_option",
                       {"sessionId": sid, "configId": "thought_level", "value": thought},
                       timeout=remaining())

        chunks = []
        def collect(update):
            nonlocal left
            remaining()
            if not isinstance(update, dict):
                return
            if update.get("sessionUpdate") != "agent_message_chunk":
                return
            content = update.get("content") or {}
            if isinstance(content, dict) and content.get("type") == "text":
                text = content.get("text")
                if isinstance(text, str):
                    if left is not None:
                        left -= len(text.encode("utf-8", "replace"))
                        if left < 0:
                            budget.reason = "output_limit"
                            raise ValueError("native output limit")
                    if text:
                        chunks.append(text)

        _check_cancel(cancel_event)
        phase = "prompt"
        prompt_sent = True
        response = client.request("session/prompt",
                                  {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]},
                                  timeout=remaining(), event=collect)
        output = "".join(chunks).strip()
        stop = response.get("stopReason")
        if stop == "refusal":
            error = "WorkBuddy native host refused the prompt"
        else:
            ok = (stop == "end_turn" and bool(output))
            if not ok:
                error = f"WorkBuddy native stage incomplete (stopReason={stop})"
    except Exception as exc:
        exception_type = type(exc).__name__
        cancelled = isinstance(exc, StageInterrupted) or (cancel_event is not None and cancel_event.is_set())
        result_unknown = prompt_sent
        error = f"WorkBuddy native fallback failed at {phase}: {exception_type}"
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    duration = round((time.monotonic() - started) * 1000)
    cancelled = cancelled or (cancel_event is not None and cancel_event.is_set())
    if cancelled:
        ok = False
        error = "用户取消运行"
    if managed:
        store.finish(cid, "interrupted" if cancelled else "completed" if ok else "failed", duration, observations,
                     route={"logical_call_id": cid,
                            "requested_config": {"host": "workbuddy", "model": model, "effort": effort},
                            "applied_config": {"host": "workbuddy", "model": model if ok else None,
                                               "effort": effort if ok else None},
                            "failover_attempts": []})
    return {
        "ok": ok, "output": output, "error": error, "call_id": cid,
        "duration_ms": duration, "prompt_sent": prompt_sent,
        "result_unknown": result_unknown, "cancelled": cancelled, "transport": "native_pipe",
        "lease": lease_info,
        "diagnostics": {"exception_type": exception_type, "phase": phase},
        "usage": {"input_tokens": None, "output_tokens": None},
        "observations": observations,
    }
