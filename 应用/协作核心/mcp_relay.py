"""A private stdio tool bridge. Check the project grant again before every call."""
import asyncio
import json
import logging
import sys
import time

from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent
from ledger_route import upstream_command, valid_role
from ledger_signals import valid_ref
from mcp_center import connect, history, load, permitted, readonly, tools, reusable_entry, reuse_signature


def _resolve_relay_policy(entry, host, name, policy):
    if policy not in ("", "shared") and not (isinstance(policy, str) and policy.startswith("role:")):
        return None
    if policy and name != "ledger_" + host:
        return None
    entry_mode = entry.get("ledger_mode", "isolated")
    entry_role = entry.get("role", "")
    if entry_mode not in ("isolated", "shared", "role"):
        return None
    if entry_mode == "shared":
        if policy not in ("", "shared"):
            return None
        return True, "", "shared"
    if policy == "shared":
        return True, "", "shared"
    if policy.startswith("role:") or entry_mode == "role":
        chosen = policy.removeprefix("role:") if policy.startswith("role:") else entry_role
        if name != "ledger_" + host or not valid_role(chosen):
            return None
        if entry_mode == "role" and entry_role != chosen:
            return None
        return False, chosen, "role:" + chosen
    return False, "", ""


def _patch_handoff_status(result, is_shared, active_role):
    if result.isError:
        return result
    payload = getattr(result, "structuredContent", None)
    if payload is None:
        items = getattr(result, "content", ())
        if len(items) == 1 and getattr(items[0], "type", None) == "text":
            try:
                payload = json.loads(items[0].text)
            except (TypeError, ValueError, AttributeError):
                payload = None
    if not isinstance(payload, dict):
        return result
    updated = dict(payload)
    if is_shared:
        updated.update(connection_mode="shared", private_scope="disabled",
                       context_scope="disabled", archive_policy="disabled")
    elif active_role:
        updated.update(connection_mode="role", private_scope="persistent",
                       context_scope="connection")
    else:
        updated.update(connection_mode="isolated", private_scope="connection",
                       context_scope="connection")
    text = json.dumps(updated, ensure_ascii=False, indent=2)
    kwargs = dict(isError=False, content=[TextContent(type="text", text=text)])
    if getattr(result, "structuredContent", None) is not None:
        kwargs["structuredContent"] = updated
    return CallToolResult(**kwargs)


async def serve(key, host, name, revision, mode, policy="", turn_ref=""):
    if mode not in ("read", "granted", "warm_read"):
        return
    if turn_ref and (name != "ledger_" + host or not valid_ref(turn_ref)):
        return
    entry = load(key).get(name)
    if not entry or entry["revision"] != revision:
        return
    warm = mode == "warm_read"
    if warm and (host != "codex" or policy or turn_ref or not reusable_entry(entry, host)):
        return
    resolved = _resolve_relay_policy(entry, host, name, policy)
    if resolved is None:
        return
    is_shared, active_role, effective_policy = resolved
    if not permitted(entry, host, mode != "granted", shared=is_shared):
        return
    override = upstream_command(entry, key, host, effective_policy) if effective_policy else None
    is_ledger = (name == "ledger_" + host)
    server = Server(name)
    async with connect(entry, key, command_override=override) as client:
        catalog = await tools(client)
        safe = {t["name"] for t in entry["tools"] if t["readOnly"]}

        signatures = {t["name"]:t.get("reuseSignature") for t in entry["tools"]}

        def available():
            current = load(key).get(name)
            if not current or current["revision"] != revision:
                return {}
            if warm and current != entry:
                return {}
            current_resolved = _resolve_relay_policy(current, host, name, policy)
            if current_resolved is None or current_resolved != (is_shared, active_role, effective_policy):
                return {}
            return {n: catalog[n] for n in permitted(current, host, mode != "granted", shared=is_shared)
                    if n in catalog and (n not in safe or readonly(catalog[n]))
                    and (not warm or signatures[n] == reuse_signature(catalog[n]))}

        @server.list_tools()
        async def listing():
            return list(available().values())

        @server.call_tool()
        async def invoke(tool_name, arguments):
            start = time.monotonic()
            status = "denied"
            try:
                if warm and tool_name in available():
                    async with asyncio.timeout(10):
                        fresh = await tools(client)
                    if tool_name not in fresh or reuse_signature(fresh[tool_name]) != signatures[tool_name]:
                        raise ValueError("工具定义变化，请刷新后重试")
                if tool_name in available():
                    status = "failed"
                    async with asyncio.timeout(175):
                        result = await client.call_tool(tool_name, arguments)
                    status = "failed" if result.isError else "completed"
                    if is_ledger and tool_name == "handoff_status" and not result.isError:
                        result = _patch_handoff_status(result, is_shared, active_role)
                    if (mode == "granted" and tool_name == "task_handoff"
                            and (arguments or {}).get("summary") and not result.isError):
                        # A hint failure must never cause a client to retry a committed write.
                        try:
                            from ledger_signals import note_write
                            note_write(key, host, entry["name"], tool_name, arguments, result,
                                       role=active_role, turn_ref=turn_ref)
                        except Exception:
                            pass
                    return result
            except Exception:
                pass
            finally:
                history(key, (entry["name"], host, tool_name if tool_name in catalog else "unknown",
                              status, round((time.monotonic() - start) * 1000)))
            return CallToolResult(isError=True, content=[TextContent(type="text", text="MCP 工具未授权或调用失败，请检查项目设置。")])

        async with stdio_server() as (r, w):
            await server.run(r, w, server.create_initialization_options())


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(serve(*sys.argv[1:]))
    except Exception:
        sys.exit(1)
