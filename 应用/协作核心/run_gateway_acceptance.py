"""Launch one detached Gateway acceptance after the WorkBuddy session becomes idle."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

from stage_executors import WorkbuddyGatewayAcp, discover_gateway

ROOT = Path(__file__).resolve().parent.parent


def save(path: Path, state: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def wait_for_idle(seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    consecutive = 0
    while time.monotonic() < deadline:
        try:
            url, password = discover_gateway()
            client = WorkbuddyGatewayAcp(url, password)
            status = client.status(timeout=min(3.0, max(0.1, deadline - time.monotonic())))
            if isinstance(status, dict) and "busy" not in status:
                status = status.get("data")
            idle = (isinstance(status, dict) and status.get("busy") is False
                    and status.get("runStatus") != "tool_executing")
            consecutive = consecutive + 1 if idle else 0
            if consecutive >= 2 and time.monotonic() < deadline:
                return True
        except Exception:
            consecutive = 0
        time.sleep(min(3.0, max(0.0, deadline - time.monotonic())))
    return False


def worker(output: Path, lock: Path, wait_seconds: int) -> int:
    state = {"status": "waiting_for_idle", "pid": os.getpid(),
             "started_at": datetime.now(timezone.utc).isoformat(),
             "model": "hy4flash-free", "effort": "high", "probe_started": False}
    try:
        save(output, state)
        if not os.environ.get("CODEBUDDY_GATEWAY_PASSWORD"):
            state["status"] = "missing_gateway_environment"
            return 2
        if not wait_for_idle(wait_seconds):
            state["status"] = "idle_wait_expired_no_call"
            return 2
        call_id = uuid.uuid4().hex
        state.update(status="probe_running", probe_started=True, reserved_call_id=call_id)
        save(output, state)
        # Exactly one invocation. The existing probe checks health and dispatch policy.
        command = [sys.executable, "-B", str(ROOT / "协作核心" / "check_workbuddy_gateway.py"),
                   "--project", str(ROOT), "--run", "--model", "hy4flash-free", "--effort", "high",
                   "--call-id", call_id]
        try:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                                    env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=90,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            state["status"] = "probe_timeout_result_unknown_no_retry"
            return 1
        state["probe_exit_code"] = result.returncode
        try:
            payload = json.loads(result.stdout.strip())
            # Only fields produced by our probe; never persist raw process output.
            keys = ("credential_available", "gateway_reachable", "prompt_sent", "status", "call_id",
                    "result_unknown", "model_applied", "reported_model", "model_source", "model_status",
                    "effort_applied", "response_matches", "response_status", "measured_usage",
                    "ledger_completed", "diagnostics", "duration_ms")
            state["probe"] = {key: payload[key] for key in keys if key in payload}
        except (ValueError, TypeError):
            state["status"] = "invalid_probe_result_no_retry"
            return 1
        passed = result.returncode == 0 and payload.get("status") == "smoke_passed"
        state["status"] = "completed" if passed else "failed_no_retry"
        return 0 if passed else 1
    except Exception:
        state["status"] = "worker_error_no_retry"
        return 1
    finally:
        state["finished_at"] = datetime.now(timezone.utc).isoformat()
        try:
            save(output, state)
        finally:
            lock.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait-seconds", type=int, default=600)
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.wait_seconds <= 1800:
        parser.error("--wait-seconds must be between 1 and 1800")
    folder = ROOT / ".runtime" / "gateway-acceptance"
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / "active.lock"
    if args.worker:
        output = args.worker.resolve()
        if output.parent != folder.resolve() or output.suffix != ".json":
            parser.error("invalid result path")
        return worker(output, lock, args.wait_seconds)
    if not os.environ.get("CODEBUDDY_GATEWAY_PASSWORD"):
        print(json.dumps({"status": "missing_gateway_environment", "launched": False}))
        return 2
    try:
        with lock.open("x", encoding="utf-8") as handle:
            handle.write(datetime.now(timezone.utc).isoformat())
    except FileExistsError:
        print(json.dumps({"status": "existing_worker_check_result", "launched": False}))
        return 2
    output = folder / (uuid.uuid4().hex + ".json")
    try:
        save(output, {"status": "launching"})
        process = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", str(output),
             "--wait-seconds", str(args.wait_seconds)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=str(ROOT), env=dict(os.environ), close_fds=True,
            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                           | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)),
        )
    except Exception:
        lock.unlink(missing_ok=True)
        save(output, {"status": "launch_failed"})
        print(json.dumps({"status": "launch_failed", "launched": False}))
        return 1
    print(json.dumps({"status": "launched", "pid": process.pid, "result_file": str(output)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
