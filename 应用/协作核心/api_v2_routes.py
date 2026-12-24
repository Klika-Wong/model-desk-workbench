"""HTTP v2 router connecting Ticket 1 (strength/env/bridge), Ticket 2 (memory/pool), and Ticket 3 (UI).

Mounted by WorkbenchUIHandler for /api/workbench/v2/* on 127.0.0.1 only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from http import HTTPStatus
import json
from pathlib import Path
from urllib.parse import parse_qs

from call_ledger import CallLedger


def _read_json_body(handler, max_bytes: int = 65536) -> dict | None:
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        handler._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid content-length"})
        return None
    if length <= 0 or length > max_bytes:
        handler._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid request body size"})
        return None
    try:
        data = json.loads(handler.rfile.read(length).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        handler._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid json"})
        return None
    if not isinstance(data, dict):
        handler._send_json(HTTPStatus.BAD_REQUEST, {"error": "json object required"})
        return None
    return data


def _load_switch_state(project: Path) -> dict:
    p = project / ".workbench" / "active-models.json"
    if p.is_file() and not p.is_symlink():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {
        "brain": {"host": "antigravity", "model": "Gemini 4 Carbon", "effort": "medium", "mode": "manual_guided", "confirmed": True},
        "worker": {"host": "workbuddy", "model": "deepseek-v4-pro", "effort": "high", "mode": "auto_acp", "confirmed": True},
    }


def _save_switch_state(project: Path, state: dict) -> None:
    d = project / ".workbench"
    d.mkdir(exist_ok=True)
    p = d / "active-models.json"
    if not p.is_symlink():
        p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _ensure_demo_pool(project: Path) -> Path:
    pool = project / ".workbench-pool-demo"
    if not pool.exists():
        (pool / "通用协作约定").mkdir(parents=True, exist_ok=True)
        (pool / "宿主踩坑经验").mkdir(parents=True, exist_ok=True)
        (pool / "通用协作约定" / "rule-independent-review.json").write_text(
            json.dumps({
                "title": "执行报告不等于验收通过",
                "kind": "agreement",
                "body": "所有执行端提交的结果必须由非执行者主脑或控制器独立校验真实文件哈希与测试输出。",
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (pool / "宿主踩坑经验" / "lesson-wb-models.json").write_text(
            json.dumps({
                "title": "WorkBuddy 动态缓存与隐藏内置模型核验",
                "kind": "lesson",
                "body": "通过桥接握手与动态匹配 acc-product-config-v3-*.json 可读取 deepseek-v4-pro、hy4flash，并通过 thought_level 控制思考强度。",
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return pool


def _format_lease_for_ui(lease: dict) -> dict:
    out = dict(lease)
    pb = out.get("primary_brain")
    if isinstance(pb, dict):
        out["primary_brain"] = pb.get("id") or pb.get("model") or json.dumps(pb, ensure_ascii=False)
    rb = out.get("reviewer_brain")
    if isinstance(rb, dict):
        out["reviewer_brain"] = rb.get("id") or rb.get("model") or json.dumps(rb, ensure_ascii=False)
    for vk in ("verdict_a", "verdict_b"):
        vv = out.get(vk)
        if isinstance(vv, dict):
            out[vk] = vv.get("verdict") or json.dumps(vv, ensure_ascii=False)
    return out


def handle_get(handler, parsed) -> None:
    project = Path(handler.exchange.project)
    path = parsed.path

    if path == "/api/workbench/v2/overview":
        import env_resolver
        import executor_bridge
        import memory_flow

        env_info = env_resolver.resolve_environment(str(project), "")
        tasks = [handler.exchange.get(t["id"]) for t in handler.exchange.list_tasks(limit=None)]
        counts: dict[str, int] = {}
        for t in tasks:
            counts[t["state"]] = counts.get(t["state"], 0) + 1
        counts["total"] = len(tasks)
        counts["in_progress"] = counts.get("queued", 0) + counts.get("running", 0) + counts.get("review", 0)
        counts["completed"] = counts.get("accepted", 0)

        leases = [_format_lease_for_ui(x) for x in executor_bridge.list_leases(str(project))]
        mem = memory_flow.MemoryFlow(str(project))
        mem_summary = mem.query(limit=200)
        try:
            calls_page = CallLedger(str(project)).page(limit=10, offset=0)
            calls_total = calls_page.get("total", 0)
        except Exception:
            calls_total = 0

        handler._send_json(HTTPStatus.OK, {
            "schema": 1,
            "project": str(project),
            "env": env_info,
            "active_models": _load_switch_state(project),
            "catalog": {
                "antigravity": ["Gemini 4 Carbon", "Gemini 4 Hydrogen", "Claude Opus 5.5", "Claude Sonnet 5.5"],
                "codex": ["gpt-6-astra", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"],
                "opencode": ["opencode-go/deepseek-v4.1-flash"],
                "workbuddy": ["deepseek-v4-pro", "deepseek-v4.1-flash", "hy4flash", "hy4flash-free", "hy4std", "glm-5.4", "kimi-k3.1-pro"],
                "api": ["deepseek-reasoner", "deepseek-r1:7b", "ds7b-fast:latest"],
            },
            "efforts": ["default", "off", "low", "medium", "high", "xhigh"],
            "task_counts": counts,
            "tasks": [{"id": t["id"], "title": t["body"]["title"], "state": t["state"], "worker": t["worker"]} for t in tasks[:30]],
            "leases": leases,
            "memory_counts": mem_summary.get("counts", {}),
            "calls_total": calls_total,
            "quotas": [
                {"name": "Antigravity", "host": "Antigravity", "remaining": None, "observed_at": "原生界面手动查看"},
                {"name": "Codex", "host": "Codex", "remaining": None, "observed_at": "按 CLI 会话反馈"},
                {"name": "OpenCode", "host": "OpenCode", "remaining": None, "observed_at": "逐次真实 Token 入账"},
                {"name": "WorkBuddy", "host": "WorkBuddy", "remaining": None, "observed_at": "原生积分无公开查询接口"},
                {"name": "Local 7B (Ollama)", "host": "Local 7B", "remaining": "本地无配额限制", "observed_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")},
            ],
        })
        return

    if path == "/api/workbench/v2/memory":
        import memory_flow
        qs = parse_qs(parsed.query, keep_blank_values=True)
        stage = (qs.get("stage", [""])[0] or "").strip() or None
        q = (qs.get("q", [""])[0] or "").strip()
        mf = memory_flow.MemoryFlow(str(project))
        res = mf.query(stage=stage, q=q, limit=100)
        settings_val = mf.get_settings() if hasattr(mf, "get_settings") else getattr(mf, "settings", {})
        if callable(settings_val):
            settings_val = settings_val()
        handler._send_json(HTTPStatus.OK, {
            "schema": 1,
            "project": str(project),
            "settings": settings_val,
            **res,
        })
        return

    if path == "/api/workbench/v2/pool":
        import pool_import
        pool_root = _ensure_demo_pool(project)
        tree = pool_import.scan_pool_tree(str(pool_root))
        handler._send_json(HTTPStatus.OK, {"schema": 1, "isolated_by_default": True, "pool_root": str(pool_root), "tree": tree})
        return

    handler._send_json(HTTPStatus.NOT_FOUND, {"error": "unknown v2 GET endpoint"})


def _normalize_brain_arg(val) -> dict | None:
    if not val:
        return None
    if isinstance(val, dict):
        return {
            "id": str(val.get("id") or "brain"),
            "host": str(val.get("host") or "manual"),
            "model": str(val.get("model") or "assigned"),
            "effort": str(val.get("effort") or "medium"),
        }
    text = str(val).strip()
    if not text:
        return None
    return {"id": text, "host": "manual", "model": text, "effort": "medium"}


def handle_post(handler, parsed) -> None:
    project = Path(handler.exchange.project)
    path = parsed.path
    body = _read_json_body(handler)
    if body is None:
        return

    try:
        if path == "/api/workbench/v2/switch":
            import hashlib
            import model_strength_switch as mss

            host = str(body.get("host", "")).strip().lower()
            role = str(body.get("role", "worker")).strip().lower()
            model = str(body.get("model", "")).strip()
            effort = str(body.get("effort", "default")).strip().lower()
            cp_sha = body.get("checkpoint_sha256")
            if not cp_sha:
                snap_raw = json.dumps(handler.exchange.handoff_snapshot(), ensure_ascii=False, sort_keys=True).encode("utf-8")
                cp_sha = hashlib.sha256(snap_raw).hexdigest()
            spec = mss.build_switch_spec(host=host, role=role, model=model, effort=effort, checkpoint_sha256=cp_sha)
            is_manual = spec.get("mode") == "manual_guided"
            confirmed = bool(body.get("confirm_manual") is True) if is_manual else True
            spec["confirmed"] = confirmed
            active = _load_switch_state(project)
            active[role] = {
                "host": host,
                "model": model,
                "effort": effort,
                "mode": spec.get("mode"),
                "confirmed": confirmed,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            _save_switch_state(project, active)
            handler._send_json(HTTPStatus.OK, {
                "ok": True,
                "manual_guided": is_manual and not confirmed,
                "steps": spec.get("steps"),
                "checkpoint_sha256": spec.get("checkpoint_sha256", cp_sha),
                "spec": spec,
                "active_models": active,
            })
            return

        if path == "/api/workbench/v2/leases":
            import executor_bridge as eb

            action = body.get("action", "assign")
            task_id = str(body.get("task_id", "")).strip()
            if action == "assign":
                pb = _normalize_brain_arg(body.get("primary_brain"))
                rb = _normalize_brain_arg(body.get("reviewer_brain"))
                if pb is None:
                    raise ValueError("primary_brain required")
                res = eb.assign_brains(str(project), task_id, primary_brain=pb, reviewer_brain=rb)
            elif action == "verdict":
                res = eb.record_brain_verdict(
                    str(project),
                    task_id,
                    brain_id=str(body.get("brain_id", "")),
                    verdict=str(body.get("verdict", "")),
                    evidence=str(body.get("evidence", "")),
                )
            elif action == "user_resolve":
                verdict = body.get("verdict")
                if not verdict and "approve" in body:
                    verdict = "accepted" if body.get("approve") else "blocked"
                res = eb.resolve_user_verdict(
                    str(project),
                    task_id,
                    verdict=str(verdict or ""),
                    note=str(body.get("note") or "user verdict from UI"),
                )
            else:
                raise ValueError("unknown lease action")
            leases = [_format_lease_for_ui(x) for x in eb.list_leases(str(project))]
            handler._send_json(HTTPStatus.OK, {"ok": True, "lease": _format_lease_for_ui(res), "leases": leases})
            return

        if path == "/api/workbench/v2/memory":
            import memory_flow

            mf = memory_flow.MemoryFlow(str(project))
            action = str(body.get("action", "propose")).strip()
            if action == "issue_grant":
                grant = mf.issue_grant(target=str(body.get("target", "settings")), ttl_seconds=int(body.get("ttl_seconds", 600)))
                token = grant.get("token") or grant.get("grant_token") if isinstance(grant, dict) else str(grant)
                handler._send_json(HTTPStatus.OK, {"ok": True, "token": token, "grant_token": token, "grant": grant})
                return
            if action == "update_settings":
                new_settings = dict(body.get("settings") or {})
                if "retention_days" in body and body["retention_days"] is not None:
                    new_settings["retention_days"] = int(body["retention_days"])
                if "version_control" in body and body["version_control"]:
                    new_settings["version_control"] = str(body["version_control"])
                updated = mf.update_settings(new_settings, grant_token=body.get("grant_token"))
                handler._send_json(HTTPStatus.OK, {"ok": True, "settings": updated})
                return

            raw_payload = body.get("payload")
            if isinstance(raw_payload, str):
                payload_dict = {"text": raw_payload}
            elif isinstance(raw_payload, dict):
                payload_dict = raw_payload
            else:
                payload_dict = {}

            kind = str(body.get("kind") or "").strip()
            entry_id = body.get("entry_id")
            if not kind and entry_id:
                existing = mf.query(limit=500)
                items = existing.get("entries") or existing.get("items") or []
                match = next((it for it in items if (it.get("id") or it.get("entry_id")) == entry_id), None)
                kind = (match.get("kind") if match else None) or "fact"
            if not kind:
                kind = "fact"

            ev = mf.append_event(
                actor=str(body.get("actor", "user")),
                event_type=action,
                kind=kind,
                payload=payload_dict,
                entry_id=entry_id,
                evidence=body.get("evidence"),
                fact_time=str(body.get("fact_time", "unknown")),
                grant_token=body.get("grant_token"),
            )
            handler._send_json(HTTPStatus.OK, {"ok": True, "event": ev})
            return

        if path == "/api/workbench/v2/pool/import":
            import memory_flow
            import pool_import

            pool_root = _ensure_demo_pool(project)
            mf = memory_flow.MemoryFlow(str(project))
            rel_paths = body.get("paths") or []
            imported = pool_import.import_to_project(str(pool_root), rel_paths, mf, actor=str(body.get("actor", "user")))
            handler._send_json(HTTPStatus.OK, {"ok": True, "imported": imported})
            return

        handler._send_json(HTTPStatus.NOT_FOUND, {"error": "unknown v2 POST endpoint"})
    except ValueError as exc:
        handler._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
