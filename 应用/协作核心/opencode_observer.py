"""OpenCode V2 read-only telemetry via the authenticated CLI; no model calls."""
from datetime import datetime, timezone
import json
import subprocess
from pathlib import Path
from urllib.parse import urlencode

from stage_executors import resolve_opencode_cli


def api_get(path, project):
    proc = subprocess.run([resolve_opencode_cli(), "api", "get", path], cwd=project,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode:
        raise RuntimeError("OpenCode 本地 API 不可用，请检查原生服务")
    return json.loads(proc.stdout)


def observe(project, get=api_get):
    """Keep aggregate observations separate from instrumented per-call records."""
    stamp = datetime.now(timezone.utc).isoformat()
    result = dict(observed_at=stamp, source="opencode-v2-api", project=str(project), errors=[])
    location = urlencode({"location[directory]": str(project)})
    try:
        limits = get("/api/experimental/usage/limits?" + location, project).get("data")
        result["limits"] = limits
        result["limits_status"] = "available" if limits is not None else "not_reported"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        result.update(limits=None, limits_status="unavailable")
        result["errors"].append("额度接口读取失败")
    try:
        # Exact directory lookup avoids attributing global or another project's usage.
        sessions = get("/api/session?" + urlencode({"directory": str(project), "limit": 1}), project).get("data", [])
        pid = sessions[0].get("projectID") if sessions else None
        if pid and pid != "global" and (Path(project) / ".git").exists():
            stats = get("/api/experimental/session/stats?" + urlencode(
                {"project": pid, "timezone": "Asia/Shanghai", "tools": "none"}), project).get("data")
            scope = "git_project"
        else:
            stats, scope = None, "directory"
        # Non-Git folders may all share a global project ID. Never use that aggregate.
        items, cursor = [], None
        for _ in range(100):
            query = {"cursor": cursor} if cursor else {"directory": str(project), "limit": 100}
            page = get("/api/session?" + urlencode(query), project)
            for item in page.get("data", []):
                if (item.get("location") or {}).get("directory", "").casefold() != str(project).casefold():
                    continue
                items.append({k: item.get(k) for k in ("id", "model", "tokens", "cost", "time", "outcome")})
            cursor = (page.get("cursor") or {}).get("next")
            if not cursor:
                break
        result.update(stats=stats, scope=scope, sessions=items, truncated=bool(cursor))
        result["usage_status"] = "available"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        result.update(stats=None, sessions=[], usage_status="unavailable")
        result["errors"].append("用量接口读取失败，已有快照保留")
    return result


def require_session(project, session, get=api_get):
    """The native CLI creates absent IDs. Verify the exact session and cwd before resume."""
    import re
    if not re.fullmatch(r"ses_[a-zA-Z0-9_-]{1,140}",session):
        raise ValueError("OpenCode 原生会话 ID 无效")
    item = get("/api/session/" + session, project).get("data") or {}
    directory = (item.get("location") or {}).get("directory")
    if item.get("id") != session or not directory or Path(directory).resolve() != Path(project).resolve():
        raise ValueError("OpenCode 无法确认此项目的原会话，未发送消息")
