"""Exercise the actual read-only stdio service with disposable workbench tasks."""
import json
import os
from pathlib import Path
import asyncio
import sys
import tempfile

CORE = Path(__file__).resolve().parents[2] / "应用" / "协作核心"


async def read(client, anchor):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    config = StdioServerParameters(command=sys.executable,
        args=["-B", "-X", "utf8", str(CORE/"global_relay_mcp.py"), "--client", client],
        env={k: os.environ[k] for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")})
    async with stdio_client(config) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert len(tools) == 1 and set(tools[0].inputSchema["properties"]) == {"anchor"}
            result = await session.call_tool("workbench_global_resume", {"anchor": anchor})
            assert not result.isError
            return result.structuredContent or json.loads(result.content[0].text)


def probe(client, anchor):
    return asyncio.run(asyncio.wait_for(read(client, anchor), timeout=60))


def run(folder):
    for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "CODEX_HOME"):
        os.environ[k] = str(folder)
    os.chdir(folder)
    sys.path.insert(0, str(CORE))
    from native_relay import registry
    from project_connector import Exchange
    from task_dialogue import Turn
    from v6_server import WorkbenchService
    assert registry().is_relative_to(folder)
    project = folder / "Demo"
    project.mkdir()
    (project/"demo.txt").write_text("demo")
    ex = Exchange(project)
    work = [ex.enqueue(title, "goal", ["demo.txt"], ["ok"])["id"] for title in ("Morning", "Other")]
    service = WorkbenchService(project, hosts_override={})
    try:
        store = service.context(project)["store"]
        def write(task, text, status="completed"):
            t = Turn(store, task, "codex", "offline", "question", {})
            t.bind("chat-" + task)
            t.visible(text)
            t.finish(status)

        def action(task, name):
            params = dict(project=str(project), task_id=task, source="codex", client="workbuddy")
            def post(**extra):
                return service.dispatch("POST", "history/continuation", {}, dict(params, **extra))
            current = post(action="status")
            return post(action=name, revision=current["revision"])

        one, two = work
        write(one, "A1")
        write(two, "B1")
        assert probe("workbuddy", "继续")["state"] == "none"
        action(one, "share")
        write(one, f"A2 `{project}`")
        data = [registry(), store.path, ex.database]
        before = [p.read_bytes() for p in data]
        result = probe("workbuddy", "continue")
        assert result["items"][0]["answer"] == "A2 当前工作区"
        assert [p.read_bytes() for p in data] == before
        assert action(one, "preview")["preview"]["items"] == result["items"]
        action(two, "share")
        assert probe("workbuddy", "继续")["state"] == "choose"
        for phrase in ("继续〈Morning〉", "RESUME   Morning"):
            assert probe("workbuddy", phrase)["items"] == result["items"]
        assert probe("workbuddy", "list interrupted")["state"] == "none"
        write(two, "partial-marker", "unknown")
        for phrase in ("哪些对话中断了", "list interrupted"):
            interrupted = probe("workbuddy", phrase)
            assert interrupted["state"] == "interrupted" and interrupted["items"] == []
            assert interrupted["candidates"] == [dict(title="Other", workspace="Demo", source="codex")]
            assert "partial-marker" not in str(interrupted)
        action(two, "revoke")
        assert probe("workbuddy", "list interrupted")["state"] == "none"
        action(one, "archive")
        assert probe("workbuddy", "继续")["state"] == "none"
        action(one, "restore")
        assert probe("workbuddy", "Morning")["items"] == result["items"]
        write(one, "不要共享 hidden-marker")
        protected = probe("workbuddy", "继续")
        assert protected["state"] == "withheld" and not protected["items"]
        assert "hidden-marker" not in str(protected)
        action(one, "revoke")
        assert probe("workbuddy", "继续")["state"] == "none"
        print("PASS V6 + stdio, latest, read-only, preview, choice, archive, restore, withheld, revoke")
    finally:
        service.shutdown()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    with tempfile.TemporaryDirectory(prefix="relay-check-") as folder:
        original = Path.cwd()
        try:
            run(Path(folder).resolve())
        finally:
            os.chdir(original)
