"""Project-scoped OpenCode V2 discovery and explicit native-session handoff."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

from opencode_observer import api_get
from stage_executors import resolve_opencode_cli


def native_api(method, path, project, body=None):
    """Use the CLI's service discovery/auth, never a model provider's API key."""
    if method == "get":
        return api_get(path, project)
    command = [resolve_opencode_cli(), "api", method, path]
    if body is not None:
        command += ["--data", json.dumps(body, ensure_ascii=False)]
    if len(subprocess.list2cmdline(command)) > 28000:
        raise ValueError("消息过长，请将交接写入工作台并只发送任务 ID。")
    result = subprocess.run(command, cwd=project, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=30,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        # Do not echo CLI diagnostics: they can contain prompts or credentials.
        raise RuntimeError("OpenCode 本机 API 请求失败，请核对原生服务及消息状态。")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def _identifier(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r"[a-zA-Z0-9_-]{1,140}", value):
        raise ValueError("OpenCode 会话或消息 ID 无效。")
    return value


def _same_project(item, project):
    directory = (item.get("location") or {}).get("directory")
    return bool(isinstance(directory, str) and Path(directory).is_absolute()
                and Path(directory).resolve() == Path(project).resolve())


def _session(project, session, api):
    _identifier(session, "ses_")
    item = api("get", "/api/session/" + session, project).get("data") or {}
    if item.get("id") != session or not _same_project(item, project):
        raise ValueError("OpenCode 会话不属于当前项目，未读取消息或发送任务。")
    return item


def _active(project, api):
    try:
        result = api("get", "/api/session/active", project)["data"]
        return result if isinstance(result, dict) else None
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def _model(item):
    model = item.get("model")
    if not isinstance(model, dict):
        return {}
    return {k: model[k] for k in ("providerID", "id", "variant") if isinstance(model.get(k), str)}


def _failure(error):
    """Classify native errors locally. Never return raw provider payloads or messages."""
    error = error if isinstance(error, dict) else {}
    kind = re.sub("[^a-z]", "", str(error.get("type", "")).lower())
    response = error.get("response")
    response = response if isinstance(response, dict) else {}
    status = str(response.get("status", response.get("statusCode", "")))
    body = response.get("body")
    if isinstance(body, str) and len(body) <= 65536:
        try:
            body = json.loads(body)
        except (ValueError, RecursionError):
            body = None
    detail = body.get("error", body) if isinstance(body, dict) else {}
    code = detail.get("code") if isinstance(detail, dict) else None
    if kind == "providerquota" or code == "insufficient_quota":
        return dict(code="insufficient_quota", hint="模型供应商额度不足，请先核对该线路的可用额度。")
    if status == "401" or kind in ("providerauth", "providerauthentication"):
        return dict(code="authentication", hint="请在 OpenCode 内核对供应商登录状态。")
    if status == "403":
        return dict(code="access_denied", hint="请核对当前账户对所选模型的访问权限。")
    if status == "429" or kind == "providerratelimit" or code == "rate_limit_exceeded":
        return dict(code="rate_limit", hint="模型供应商限流，请核对恢复时间。")
    if kind in ("providernetwork", "providertimeout"):
        return dict(code="provider_network", hint="请核对 OpenCode 到模型供应商的网络连接。")
    if re.fullmatch(r"5[0-9]{2}", status):
        return dict(code="provider_unavailable", hint="模型供应商服务出现错误，请核对其服务状态。")
    return dict(code="unknown", hint="请在 OpenCode 原会话中查看本轮错误。")


def _summary(item, active):
    # Whitelist public metadata. No credentials, permissions, prompts or reasoning.
    return dict(session=item["id"], title=item.get("title", ""),
                directory=item["location"]["directory"],
                model=_model(item),
                activity=("unknown" if active is None else
                          "running" if item["id"] in active else "idle"),
                outcome=item.get("outcome"), time=item.get("time", {}))


def discover(project, *, cursor="", limit=20, api=native_api):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit 应为 1 至 50。")
    query = ({"cursor": cursor} if cursor else
             {"directory": str(project), "limit": limit, "order": "desc", "archived": "false",
              "parentID": "null"})
    page = api("get", "/api/session?" + urlencode(query), project)
    active = _active(project, api)
    # Cursors carry filters in OpenCode. Recheck every item even with a supplied cursor.
    items = [item for item in page.get("data", [])
             if _same_project(item, project) and not (item.get("time") or {}).get("archived")
             and not item.get("parentID")]
    return dict(project=str(project), service="available", sessions=[_summary(i, active) for i in items],
                next_cursor=(page.get("cursor") or {}).get("next"),
                identity="native_session", provider_key_required=False,
                next="Select an exact session ID, then use state or prompt.")


def _message_id(project, session, client, request_id):
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", request_id):
        raise ValueError("prompt 必须提供稳定的 request_id（字母、数字、下划线或连字符，最多100位）。")
    scope = [os.path.normcase(str(Path(project).resolve())), session, client, request_id]
    return "msg_" + hashlib.sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()[:40]


def send(project, session, prompt, request_id, *, client, task=None, api=native_api):
    item = _session(project, session, api)
    if (item.get("time") or {}).get("archived"):
        raise ValueError("此 OpenCode 会话已归档，请明确选择可用会话。")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 12000:
        raise ValueError("prompt 应为 1 至 12000 字符。")
    ident = _message_id(project, session, client, request_id)
    metadata = dict(workbench_project=str(project), workbench_client=client,
                    workbench_request=request_id)
    if task:
        metadata["workbench_task"] = task["id"]
        # Only a pointer to shared records; native/private chat history stays in its host.
        prompt = ("[工作台任务转交]\n" + json.dumps(task, ensure_ascii=False) +
                  "\n先用 workbench_get 和 workbench_task_handoff 核对最新任务与交接。\n\n" + prompt)
    body = dict(id=ident, text=prompt, delivery="queue", metadata=metadata)
    result = dict(project=str(project), session=session, message_id=ident,
                  request_id=request_id, model=_summary(item, None)["model"])
    try:
        receipt = api("post", "/api/session/" + session + "/prompt", project, body).get("data") or {}
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        # The server may already have accepted it. Never replay automatically.
        return dict(result, status="unknown",
                    next="Use state with this session and message_id; do not send a new request_id.")
    if receipt.get("id") != ident or receipt.get("sessionID") != session:
        return dict(result, status="unknown", next="Check state with this session and message_id.")
    return dict(result, status="queued", next="Use state with this session and message_id.")


def state(project, session, *, message_id="", api=native_api):
    item = _session(project, session, api)
    result = dict(project=str(project), **_summary(item, _active(project, api)))
    if not message_id:
        return result
    _identifier(message_id, "msg_")
    result.update(message_id=message_id, status="unknown", reply="")
    inbox = api("get", "/api/session/" + session + "/inbox", project).get("data", [])
    if any(row.get("id") == message_id for row in inbox):
        return dict(result, status="queued")
    # Find the exact user message. Bound the read and report truncation, never
    # substitute the latest answer from an unrelated turn.
    rows, cursor = [], None
    for _ in range(5):
        query = {"cursor": cursor} if cursor else {"order": "desc", "limit": 50}
        page = api("get", "/api/session/" + session + "/message?" + urlencode(query), project)
        rows.extend(page.get("data", []))
        found = next((n for n, row in enumerate(rows) if row.get("id") == message_id), None)
        if found is not None:
            if rows[found].get("type") != "user":
                raise ValueError("消息 ID 必须指向用户转交消息。")
            turn = []
            for row in reversed(rows[:found]):
                if row.get("type") in ("user", "synthetic", "idle"):
                    if row.get("type") == "idle":
                        result["status"] = row.get("outcome", "unknown")
                        if result["status"] == "failed":
                            last_error = turn[-1].get("error") if turn else None
                            result["failure"] = _failure(row.get("error") or last_error)
                    else:
                        result["status"] = "superseded"
                    break
                if row.get("type") == "assistant":
                    turn.append(row)
            else:
                result["status"] = "running" if result["activity"] == "running" else "unknown"
            if turn and _model(turn[-1]):
                result["turn_model"] = _model(turn[-1])
            texts = [part["text"] for row in turn for part in row.get("content", [])
                     if part.get("type") == "text" and isinstance(part.get("text"), str)]
            reply = "\n".join(texts)
            result.update(reply=reply[:12000], reply_truncated=len(reply) > 12000)
            return result
        cursor = (page.get("cursor") or {}).get("next")
        if not cursor:
            break
    return dict(result, history_truncated=bool(cursor),
                next="Message not found in the checked window; do not assume it was not sent.")


def request(exchange, client, action="list", *, session="", prompt="", request_id="",
            message_id="", task_id="", cursor="", limit=20, execution_dir=None, api=native_api):
    project = Path(execution_dir or exchange.project).resolve()
    if action == "list":
        return discover(project, cursor=cursor, limit=limit, api=api)
    if action == "state":
        return state(project, session, message_id=message_id, api=api)
    if action != "prompt":
        raise ValueError("action 仅支持 list、state、prompt。")
    if not client:
        raise ValueError("发送消息需要绑定客户端标识。")
    task = None
    if task_id:
        spec = exchange.get(task_id)
        handoff = exchange.task_handoff(task_id)
        task = dict(id=task_id, project=str(exchange.project), state=spec["state"],
                    title=spec["body"]["title"], handoff_revision=handoff["revision"])
    return send(project, session, prompt, request_id, client=client, task=task, api=api)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--client", default="codex")
    parser.add_argument("action", choices=("list", "state", "prompt"))
    parser.add_argument("--session", default="")
    parser.add_argument("--message-id", default="")
    parser.add_argument("--request-id", default="")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--cursor", default="")
    args = parser.parse_args()
    from project_connector import Exchange
    try:
        result = request(Exchange(args.project), args.client, args.action, session=args.session,
                         message_id=args.message_id, request_id=args.request_id, task_id=args.task_id,
                         cursor=args.cursor, prompt=sys.stdin.read() if args.action == "prompt" else "")
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        parser.exit(1, "OpenCode bridge request failed; verify project, native service and parameters.\n")


if __name__ == "__main__":
    main()
