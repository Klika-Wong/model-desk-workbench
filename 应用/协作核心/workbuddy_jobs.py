"""Independent Gateway jobs; never replay a possibly accepted dispatch."""
import hashlib
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request
import uuid

from call_ledger import CallLedger
from stage_executors import discover_gateway, prepare_stage_prompt, _check_cancel


def _unwrap(value):
    if isinstance(value, dict) and isinstance(value.get("data"), dict):
        return value["data"]
    return value


def run_workbuddy_job_stage(project_root, stage, handoff, *, ledger_project=None,
                           timeout=180, ledger=None, call_id=None, task_id=None,
                           attempt=1, cancel_event=None):
    root = Path(project_root).resolve(strict=True)
    prompt, audit = prepare_stage_prompt(root, stage, handoff)
    _check_cancel(cancel_event)
    base, password = discover_gateway()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    cid = call_id or uuid.uuid4().hex
    managed = ledger is None
    if not managed and not call_id:
        raise ValueError("external ledger requires call_id")
    store = ledger or CallLedger(ledger_project or root)
    model, effort = stage["model"], stage.get("effort") or "medium"
    requested = {"host": "workbuddy", "model": model, "effort": effort}
    applied = {"host": "workbuddy", "model": None, "effort": None}
    if managed:
        store.begin(cid, {"task_id": task_id or f"{stage['goal_id']}:{stage['stage_id']}",
                          "phase": "review", "attempt": attempt, "agent": "workbuddy",
                          "model": model, "usage_profile": "workbuddy-jobs-v1",
                          "prompt_digest": hashlib.sha256(prompt.encode()).hexdigest()})

    def request(method, path, body=None):
        _check_cancel(cancel_event)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("job deadline exceeded")
        req = urllib.request.Request(base + path,
            data=None if body is None else json.dumps(body).encode("utf-8"), method=method,
            headers={"Authorization": "Bearer " + password, "X-CodeBuddy-Request": "1",
                     "Content-Type": "application/json", "Accept": "application/json"})
        with opener.open(req, timeout=min(10, remaining)) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError("job response exceeds bound")
            value = _unwrap(json.loads(raw.decode("utf-8")))
            if not isinstance(value, dict):
                raise ValueError("invalid job response")
            return value

    job_id = None
    sent = False
    settled = False
    alive = None
    ok = False
    output = ""
    phase = "dispatch"
    error_type = None
    lifecycle = None
    try:
        sent = True  # A failed POST may still have been accepted: never dispatch again.
        created = request("POST", "/api/v1/jobs", {"prompt": prompt, "cwd": str(root),
                          "model": model, "effort": effort, "bgIsolation": "none"})
        job = created.get("job", created)
        job_id = job.get("id")
        if not isinstance(job_id, str) or not job_id:
            raise ValueError("missing job id")
        applied.update({key: job[key] for key in ("model", "effort")
                        if isinstance(job.get(key), str) and job[key]})
        path = "/api/v1/jobs/" + urllib.parse.quote(job_id, safe="")
        phase = "poll"
        while True:
            current = request("GET", path)
            job = current.get("job", current)
            applied.update({key: job[key] for key in ("model", "effort")
                            if isinstance(job.get(key), str) and job[key]})
            settled = job.get("settled") is True
            alive = job.get("alive") if type(job.get("alive")) is bool else None
            lifecycle = job.get("state")
            if settled:
                break
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
        # Keep the latest observed route if polling or transcript retrieval fails.
        # The documented finite ACP replay avoids tailing a settled but alive worker forever.
        phase = "transcript"
        transcript = request("GET", path + "/transcript")
        chunks = []
        for entry in transcript.get("updates", []):
            update = (entry.get("params") or {}).get("update") or entry.get("update") or entry
            if update.get("sessionUpdate") == "agent_message_chunk":
                content = update.get("content") or {}
                if content.get("type") == "text" and isinstance(content.get("text"), str):
                    chunks.append(content["text"])
        output = "".join(chunks).strip()
        ok = lifecycle == "done" and bool(output)
    except Exception as exc:
        error_type = type(exc).__name__
    duration = round((time.monotonic() - started) * 1000)
    observations = [{"id": cid + ":" + metric, "metric": metric + "_tokens", "value": None,
                     "quality": "unknown", "source": "workbuddy-jobs"} for metric in ("input", "output")]
    if managed:
        store.finish(cid, "completed" if ok else "failed", duration, observations,
                     route={"logical_call_id": cid, "requested_config": requested,
                            "applied_config": applied, "failover_attempts": []})
    return {"ok": ok, "output": output, "error": "" if ok else "jobs_incomplete_check_diagnostics",
            "call_id": cid, "job_id": job_id, "transport": "jobs", "prompt_sent": sent,
            "result_unknown": sent and not settled, "duration_ms": duration,
            "requested_config": requested, "applied_config": applied,
            "usage": {"input_tokens": None, "output_tokens": None}, "observations": observations,
            "context_audit": audit, "diagnostics": {"exception_type": error_type, "phase": phase,
                "settled": settled, "alive": alive, "state": lifecycle}}
