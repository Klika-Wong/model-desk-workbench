"""Real executor runners (OpenCode CLI & WorkBuddy ACP) for StageController with CallLedger recording."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

from call_ledger import CallLedger
import model_strength_switch as mss
from usage_import import import_events


DEFAULT_OPENCODE_CANDIDATES = (
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\ai.opencode.desktop\resources\opencode-cli.exe"),
    os.path.expandvars(r"%USERPROFILE%\.opencode\bin\opencode.exe"),
)
DEFAULT_WB_HOME = r"D:\WorkBuddy"
DEFAULT_WB_PROFILE = os.path.expandvars(r"%APPDATA%\WorkBuddy")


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


def run_opencode_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    executable: str | None = None,
    timeout: int = 180,
) -> dict:
    """Run one stage via OpenCode CLI (`--format json`) and record real metrics in CallLedger."""
    exe = resolve_opencode_cli(executable)
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    model = stage["model"]
    prompt = stage["prompt"]
    if handoff:
        prompt += f"\n\n[VERIFIED_UPSTREAM_HANDOFF sha256={handoff['handoff_sha256']}]\n"

    call_id = uuid.uuid4().hex
    ledger = CallLedger(ledger_root)
    ledger.begin(
        call_id,
        {
            "task_id": f"{stage['goal_id']}:{stage['stage_id']}",
            "phase": "review",
            "attempt": 1,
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
    try:
        proc = subprocess.Popen(
            [exe, "run", "--model", model, "--format", "json", prompt],
            cwd=str(proj),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert proc.stdout is not None
        deadline = started + timeout
        for line in proc.stdout:
            if time.monotonic() > deadline:
                raise TimeoutError(f"OpenCode stage timed out after {timeout}s")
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
        code = proc.wait(timeout=max(1, int(deadline - time.monotonic())))
    except BaseException as exc:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        dur_ms = round((time.monotonic() - started) * 1000)
        ledger.finish(call_id, "failed", dur_ms, observations)
        return {"ok": False, "output": "".join(text_chunks), "error": f"{type(exc).__name__}: {exc}", "call_id": call_id, "usage": usage_summary}
    finally:
        if proc is not None and proc.stdout is not None:
            proc.stdout.close()

    dur_ms = round((time.monotonic() - started) * 1000)
    ok = code == 0 and bool("".join(text_chunks).strip())
    ledger.finish(call_id, "completed" if ok else "failed", dur_ms, observations)
    output_text = "".join(text_chunks).strip()
    return {
        "ok": ok,
        "output": output_text,
        "error": "" if ok else f"opencode exit={code}",
        "call_id": call_id,
        "duration_ms": dur_ms,
        "usage": usage_summary,
    }


def run_workbuddy_acp_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    wb_home: str = DEFAULT_WB_HOME,
    wb_profile: str = DEFAULT_WB_PROFILE,
    timeout: int = 180,
) -> dict:
    """Run one stage via standalone WorkBuddy ACP JSON-RPC and record honest metrics in CallLedger."""
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    home = Path(wb_home).resolve(strict=True)
    profile = Path(wb_profile).resolve(strict=True)
    exe = home / "WorkBuddy.exe"
    cli = home / "resources/app.asar.unpacked/cli/bin/codebuddy"
    if not exe.is_file() or not cli.is_file():
        raise FileNotFoundError(f"WorkBuddy installation incomplete at {home}")

    model = stage["model"]
    effort = stage.get("effort", "medium")
    prompt = stage["prompt"]
    if handoff:
        prompt += f"\n\n[VERIFIED_UPSTREAM_HANDOFF sha256={handoff['handoff_sha256']}]\n"

    call_id = uuid.uuid4().hex
    ledger = CallLedger(ledger_root)
    ledger.begin(
        call_id,
        {
            "task_id": f"{stage['goal_id']}:{stage['stage_id']}",
            "phase": "review",
            "attempt": 1,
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
    proc = None
    try:
        proc = subprocess.Popen(
            args,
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
        deadline = started + timeout

        def _rpc(req_id: int, method: str, params: dict) -> dict:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"WorkBuddy ACP timed out on {method}")
                line = proc.stdout.readline()
                if not line:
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
        tl = "high" if effort in ("high", "xhigh") else "enabled"
        try:
            _rpc(4, "session/set_config_option", {"sessionId": session_id, "configId": "thought_level", "value": tl})
        except Exception:
            pass
        prompt_res = _rpc(5, "session/prompt", {"sessionId": session_id, "prompt": [{"type": "text", "text": prompt}]})
        ok = bool("".join(chunks).strip())
        stop_reason = prompt_res.get("stopReason") if isinstance(prompt_res, dict) else None
        err = "" if ok else f"empty response from WorkBuddy ACP (stopReason={stop_reason})"
    except BaseException as exc:
        ok = False
        err = f"{type(exc).__name__}: {exc}"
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
        {"id": f"{call_id}:input", "metric": "input_tokens", "value": None, "quality": "unknown", "source": "workbuddy-acp"},
        {"id": f"{call_id}:output", "metric": "output_tokens", "value": None, "quality": "unknown", "source": "workbuddy-acp"},
    ]
    ledger.finish(call_id, "completed" if ok else "failed", dur_ms, obs)
    return {
        "ok": ok,
        "output": "".join(chunks).strip(),
        "error": err,
        "call_id": call_id,
        "duration_ms": dur_ms,
        "usage": {"input_tokens": None, "output_tokens": None, "note": "WorkBuddy ACP native tokens unknown"},
    }


def run_codex_stage(
    project_root: str | Path,
    stage: dict,
    handoff: dict | None,
    *,
    ledger_project: str | Path | None = None,
    timeout: int = 180,
) -> dict:
    """Run one stage via Codex CLI (`codex exec -s read-only`) and record metrics in CallLedger."""
    exe = shutil.which("codex")
    if not exe:
        raise FileNotFoundError("codex CLI not found on PATH")
    proj = Path(project_root).resolve(strict=True)
    ledger_root = Path(ledger_project).resolve(strict=True) if ledger_project else proj
    model = stage["model"]
    effort = stage.get("effort", "low")
    prompt = stage["prompt"]
    if handoff:
        prompt += f"\n\n[VERIFIED_UPSTREAM_HANDOFF sha256={handoff['handoff_sha256']}]\n"

    call_id = uuid.uuid4().hex
    ledger = CallLedger(ledger_root)
    ledger.begin(
        call_id,
        {
            "task_id": f"{stage['goal_id']}:{stage['stage_id']}",
            "phase": "review",
            "attempt": 1,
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
        "read-only",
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
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        ok = proc.returncode == 0 and bool(out)
        err = "" if ok else (proc.stderr or f"codex exit={proc.returncode}")[:400]
    except BaseException as exc:
        out, ok, err = "", False, f"{type(exc).__name__}: {exc}"

    dur_ms = round((time.monotonic() - started) * 1000)
    obs = [
        {"id": f"{call_id}:input", "metric": "input_tokens", "value": None, "quality": "unknown", "source": "codex-cli-exec"},
        {"id": f"{call_id}:output", "metric": "output_tokens", "value": None, "quality": "unknown", "source": "codex-cli-exec"},
    ]
    ledger.finish(call_id, "completed" if ok else "failed", dur_ms, obs)
    return {
        "ok": ok,
        "output": out,
        "error": err,
        "call_id": call_id,
        "duration_ms": dur_ms,
        "usage": {"input_tokens": None, "output_tokens": None, "note": "codex plain exec stdout tokens unknown"},
    }
