"""Project-scoped Magpie skills and text-only access to the local image MCP."""
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
import win32crypt

from workbuddy_gateway import MAGPIE, authorize, local_settings
from magpie_offline import environment, require_listener, require_offline


def cli(*args):
    require_offline()
    result = subprocess.run([str(local_settings() / "magpie.exe"), *map(str, args)],
                            env=environment(), capture_output=True, timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError(f"Magpie 操作失败（{args[0]}，退出码 {result.returncode}）")
    return result.stdout.decode("utf-8-sig")


def skill_state(project):
    # The CLI redirects this standard data directory when the user moves it.
    library = Path.home() / ".config/magpie/library.json"
    data = json.loads(library.read_bytes()) if library.is_file() else {}
    names = sorted(item["name"] for item in data.get("skills") or [] if isinstance(item.get("name"), str))
    rows = json.loads(cli("library", "project", "--json")) or []
    current = next((row for row in rows if Path(row["dir"]) == project), None)
    return {"available": names, "registered": current is not None,
            "assigned": (current or {}).get("skills") or {},
            "placed": (current or {}).get("placed") or [],
            "other_worktrees": bool((current or {}).get("trees")) and not (current or {}).get("mainOnly")}


def set_skill(project, skill, agents):
    if not re.fullmatch(r"[\w][\w.-]{0,127}", skill):
        raise ValueError("技能名称无效")
    if len(agents) > 64 or any(not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", a) or a in {"none", "all"}
                               for a in agents):
        raise ValueError("必须填写具体客户端 ID")
    before = skill_state(project)
    if skill not in before["available"]:
        raise ValueError("请先在 Magpie 技能库中登记此技能")
    if before["other_worktrees"]:
        raise ValueError("此项目还会同步到其他工作树，请先在 Magpie 项目设置中限定当前工作树")
    targets = sorted(set(agents))
    if sorted(before["assigned"].get(skill) or []) == targets and (targets or skill not in before["assigned"]):
        return before
    if not before["registered"]:
        cli("library", "project", "add", project)
        cli("library", "project", "main-only", project, "on")
    args = ("library", "project", "skill")
    if not targets:
        cli(*args, "rm", project, skill)
    elif skill in before["assigned"]:
        cli(*args, "agents", project, skill, ",".join(targets))
    else:
        cli(*args, "add", project, skill, "agents=" + ",".join(targets))
    after = skill_state(project)
    if sorted(after["assigned"].get(skill) or []) != targets or (not targets and skill in after["assigned"]):
        raise ValueError("Magpie 未确认请求的技能分配")
    return after


def image_key():
    path = local_settings() / "magpie-image.dpapi"
    return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1].decode()


def permit_selected_image_model(model):
    # Magpie runs its image endpoint under the caller key's model restrictions.
    if not isinstance(model, str) or not re.fullmatch(r"[\w.-]+/[\w.:-]+(?:/[\w.:-]+)*", model):
        raise ValueError("请选择一个具体的供应商/图片型号")
    rows = [line.split() for line in cli("gateway-key", "list").splitlines()]
    ids = [row[0] for row in rows if len(row) > 1 and row[1] == "PersonalWorkbench-Image"]
    if len(ids) != 1:
        raise ValueError("本机没有唯一的工作台绘图密钥")
    cli("gateway-key", "models", ids[0], model)


async def image_call(tool=None, arguments=None):
    require_listener()
    async with httpx.AsyncClient(trust_env=False, headers={"x-api-key": image_key()}, timeout=90) as client:
        async with streamable_http_client(MAGPIE + "/mcp/magpie/image", http_client=client) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                if tool is None:
                    return [entry.name for entry in (await session.list_tools()).tools]
                return await session.call_tool(tool, arguments)


def image_jobs(exchange):
    with exchange.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS magpie_image_jobs (id TEXT PRIMARY KEY)")


def public_result(exchange, result):
    if result.isError:
        raise ValueError("Magpie 绘画失败，请在本机核对绘画模型与账户状态")
    meta = result.meta or {}
    pending = meta.get("usemagpie.ai/pending")
    if isinstance(pending, str) and pending:
        image_jobs(exchange)
        with exchange.connect() as db:
            db.execute("INSERT OR IGNORE INTO magpie_image_jobs VALUES (?)", (pending,))
        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(
            {"state": "pending", "job_id": pending, "next_tool": "workbench_magpie_image_result"}))])
    blocks = [b for b in result.content if isinstance(b, types.ImageContent)]
    for item in meta.get("usemagpie.ai/files") or []:
        link = item.get("url", "")
        u = urlsplit(link)
        if (not item.get("inline") and u.scheme == "http" and u.netloc == "127.0.0.1:3425"
                and u.path.startswith("/mcp/magpie/image/files/")):
            blocks.append(types.TextContent(type="text", text=link))
    if not blocks:
        raise ValueError("Magpie 没有返回图片或本机结果链接")
    return types.CallToolResult(content=blocks)


def bind(server, exchange):
    @server.tool()
    def workbench_magpie_skills() -> dict:
        """List installed Magpie skills and their client assignments in the bound project."""
        return skill_state(exchange.project)

    @server.tool()
    def workbench_magpie_set_skill(skill: str, agents: list[str]) -> dict:
        """Set the complete client ID list for one installed skill in this project. [] removes it here."""
        return set_skill(exchange.project, skill, agents)

    @server.tool()
    async def workbench_magpie_image_status() -> dict:
        """Discover authorized image tools and the explicitly configured image model, without inference."""
        return {"tools": await image_call(), "model": json.loads(cli("settings", "get", "imageGen", "--json")) or None}

    @server.tool()
    async def workbench_magpie_draw(prompt: str) -> types.CallToolResult:
        """Generate one image from text using the image model configured in Magpie. No file inputs."""
        if not prompt.strip() or len(prompt) > 8000:
            raise ValueError("绘图提示应为 1 到 8000 个字符")
        model = json.loads(cli("settings", "get", "imageGen", "--json"))
        if not model:
            raise ValueError("请在 Magpie 设置 → 模型 → 图片生成 中明确选择绘画模型")
        authorize()
        permit_selected_image_model(model)
        return public_result(exchange, await image_call("generate_image", {"model": model, "prompt": prompt, "n": 1}))

    @server.tool()
    async def workbench_magpie_image_result(job_id: str) -> types.CallToolResult:
        """Retrieve a pending image previously submitted from this project."""
        image_jobs(exchange)
        with exchange.connect() as db:
            if not db.execute("SELECT 1 FROM magpie_image_jobs WHERE id=?", (job_id,)).fetchone():
                raise ValueError("该项目没有此绘画任务")
        return public_result(exchange, await image_call("generation_result", {"id": job_id}))
