"""Probe the logged-in Gateway; --run performs one explicit, gated smoke call."""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import tempfile
import uuid

from call_ledger import CallLedger
from dispatch_policy import evaluate_dispatch
from stage_executors import discover_gateway, run_workbuddy_job_stage


_EXPECTED_RESPONSE = "GATEWAY_OK"
_USAGE_FIELDS = ("input_tokens", "output_tokens")
_MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/@#+-]{0,199}")


def _receipt_usage(record):
    """Read genuine ledger counters, never a total inferred from the reply."""
    observations = (record.get("result") or {}).get("observations") or []
    usage = dict.fromkeys(_USAGE_FIELDS)
    for field in _USAGE_FIELDS:
        actual = {obs["value"] for obs in observations if isinstance(obs, dict)
                  and obs.get("metric") == field and obs.get("quality") == "actual"
                  and type(obs.get("value")) is int and obs["value"] >= 0}
        if len(actual) == 1:
            usage[field] = actual.pop()
    return usage


def _response_evidence(result, requested_model, requested_effort):
    """Report the Gateway's model ID, not an inferred upstream provider."""
    applied = result.get("applied_config")
    applied = applied if isinstance(applied, dict) else {}
    model = applied.get("model")
    model = model if isinstance(model, str) and _MODEL_ID.fullmatch(model) else None
    output = result.get("output")
    output = output.strip() if isinstance(output, str) else ""
    response_status = "missing" if not output else "match" if output == _EXPECTED_RESPONSE else "mismatch"
    return {"reported_model": model, "model_source": "gateway_job" if model is not None else "unknown",
            "model_status": "unknown" if model is None else "match" if model == requested_model else "mismatch",
            "model_applied": model == requested_model,
            "effort_applied": applied.get("effort") == requested_effort,
            "response_status": response_status, "response_matches": response_status == "match"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--call-id", type=lambda value: uuid.UUID(value).hex)
    parser.add_argument("--effort", choices=("medium", "high"), default="high")
    args = parser.parse_args()
    summary = {"credential_available": bool(os.environ.get("CODEBUDDY_GATEWAY_PASSWORD")),
               "gateway_reachable": False, "prompt_sent": False}

    def finish(status: str, code: int) -> int:
        print(json.dumps(dict(summary, status=status), ensure_ascii=False))
        return code

    if not summary["credential_available"]:
        return finish("missing_gateway_environment", 2)
    try:
        discover_gateway()
        summary["gateway_reachable"] = True
    except Exception:
        return finish("gateway_discovery_failed", 2)
    if not args.run:
        return finish("health_probe_passed", 0)
    if not args.model:
        parser.error("--run requires an explicit --model")
    project = args.project.resolve(strict=True)
    gate = evaluate_dispatch(project, host="workbuddy", model=args.model, effort=args.effort)
    if not gate["allow"]:
        return finish("dispatch_gate_denied", 3)
    call_id = args.call_id or uuid.uuid4().hex
    summary["call_id"] = call_id
    try:
        # Use an empty workspace so the smoke prompt has no project files to inspect.
        with tempfile.TemporaryDirectory(prefix="workbuddy-gateway-smoke-") as workspace:
            result = run_workbuddy_job_stage(
                workspace,
                {"goal_id": "gateway-smoke", "stage_id": call_id,
                 "model": args.model, "effort": args.effort,
                 "prompt": f"只回复 {_EXPECTED_RESPONSE}。不要调用工具，不读写文件，不执行命令。"},
                None, ledger_project=project, timeout=45, call_id=call_id,
            )
        summary.update(prompt_sent=bool(result.get("prompt_sent")),
                       result_unknown=bool(result.get("result_unknown")),
                       measured_usage=dict.fromkeys(_USAGE_FIELDS), ledger_completed=None)
        summary.update(_response_evidence(result, args.model, args.effort))
        summary["diagnostics"] = result.get("diagnostics")
        summary["duration_ms"] = result.get("duration_ms")
        summary["job_id"] = result.get("job_id")
        summary["transport"] = result.get("transport")
        record = CallLedger(project).get(call_id)
        summary["measured_usage"] = _receipt_usage(record)
        summary["ledger_completed"] = (record.get("result") or {}).get("outcome") == "completed"
        passed = (result.get("ok") and summary["model_applied"] and summary["effort_applied"]
                  and summary["response_matches"] and summary["ledger_completed"])
        return finish("smoke_passed" if passed else "smoke_failed_no_retry", 0 if passed else 1)
    except Exception:
        # Transport exceptions may contain server text; never print them or retry.
        return finish("smoke_error_no_retry_check_ledger", 1)


if __name__ == "__main__":
    raise SystemExit(main())
