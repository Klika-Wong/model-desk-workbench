"""Task chat over the same verified WorkBuddy native ACP transport as stage execution."""
from pathlib import Path

import model_strength_switch
import json

import workbuddy_executor
import workbuddy_host_bridge


def transcript_path(profile, session):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,180}", session):
        return None
    matches = list((Path(profile) / "projects").glob("*/" + session + ".jsonl"))
    return matches[0] if len(matches) == 1 else None


def transcript_offset(profile, session):
    try:
        path = transcript_path(profile, session)
        return path.stat().st_size if path else 0
    except OSError:
        return None


def transcript_usage(profile, project, session, offset, prompt, *, end=None):
    """Match appended assistant messages to this exact native user message."""
    if offset is None:
        return {}
    try:
        path = transcript_path(profile, session)
        if not path:
            return {}
        limit = path.stat().st_size if end is None else end
        if not 0 < limit - offset <= 8 * 1024 * 1024:
            return {}
        with path.open("rb") as source:
            source.seek(offset)
            lines = source.read(limit - offset).splitlines()
        owner = None
        chain = set()
        counts = {}
        for line in lines:
            row = json.loads(line)
            if row.get("type") != "message" or row.get("sessionId") != session or Path(row.get("cwd") or ".").resolve() != project:
                continue
            ident = row.get("id")
            if not ident:
                continue
            if row.get("role") == "user":
                if owner:
                    return {}
                content = row.get("content")
                if isinstance(content,list) and any(isinstance(b,dict) and b.get("type") in ("text","input_text") and b.get("text")==prompt for b in content):
                    owner = ident
                    chain.add(ident)
            elif owner and row.get("parentId") in chain:
                chain.add(ident)
                if row.get("role") == "assistant":
                    counts[ident] = (row.get("message") or {}).get("usage") or {}
        return {dest:sum(r[src] for r in counts.values()) for dest,src in (
                    ("input_tokens","input_tokens"),("output_tokens","output_tokens"),
                    ("cache_read_tokens","cache_read_input_tokens"),("cache_write_tokens","cache_creation_input_tokens"),
                    ("reasoning_tokens","reasoning_tokens"))
                if counts and all(type(r.get(src)) is int and r[src]>=0 for r in counts.values())}
    except (OSError,ValueError,TypeError):
        return {}



def run(store, selection, turn, cancel):
    config = store.cards.get_workbuddy_config()
    profile = config["profile"]
    info = workbuddy_executor.installation(config["home"])
    model = selection["model"]
    root = str(store.project.resolve())
    client = workbuddy_host_bridge.create_client(info, Path(root), profile, model, persistent=True)
    client.cancel_check = cancel.is_set
    try:
        hello = client.request("initialize", dict(protocolVersion=1, clientCapabilities={},
                               clientInfo=dict(name="personal-workbench", version="3.1")))
        from mcp_center import acp
        params = dict(cwd=root, mcpServers=acp(root, "workbuddy"))
        if turn.native:
            if not hello.get("agentCapabilities", {}).get("loadSession"):
                raise ValueError("WorkBuddy 当前版本不支持恢复旧会话")
            client.session_id = turn.native
            loaded = client.request("session/load", dict(params, sessionId=turn.native))
            if loaded.get("sessionId", turn.native) != turn.native:
                raise ValueError("WorkBuddy 未恢复指定的任务会话")
        else:
            new = client.request("session/new", params)
            turn.bind(new.get("sessionId"))
            client.session_id = turn.native
        for key, value in (("model", model), ("thought_level", model_strength_switch.workbuddy_thought_level(selection["effort"]))):
            reply = client.request("session/set_config_option", dict(sessionId=turn.native, configId=key, value=value))
            if not any(opt.get("id") == key and opt.get("currentValue") == value for opt in reply.get("configOptions", [])):
                raise ValueError("WorkBuddy 未确认本轮配置：" + key)
        def collect(update):
            if update.get("sessionUpdate") in ("tool_call", "tool_call_update"):
                turn.observe_tool(update)
            content = update.get("content") or {}
            if update.get("sessionUpdate") == "agent_message_chunk" and content.get("type") == "text":
                turn.visible(content.get("text") or "")
        offset = transcript_offset(profile, turn.native)
        turn.dispatched = True
        outcome = client.request("session/prompt", dict(sessionId=turn.native, prompt=[dict(type="text", text=turn.prompt)]),
                                 timeout=180, event=collect)
        raw = outcome.get("usage") or {}
        counters = {key:raw[source] for key,source in (
            ("input_tokens","inputTokens"), ("output_tokens","outputTokens"),
            ("cache_read_tokens","cachedReadTokens"), ("cache_write_tokens","cachedWriteTokens"),
            ("reasoning_tokens","thoughtTokens"))
            if type(raw.get(source)) is int and raw[source] >= 0}
        if not all(k in counters for k in ("input_tokens","output_tokens","cache_read_tokens","cache_write_tokens")):
            measured = transcript_usage(profile,store.project,turn.native,offset,turn.prompt)
            counters = {**measured, **counters}
        return dict(ok=outcome.get("stopReason") == "end_turn", usage=counters)
    finally:
        client.close()
