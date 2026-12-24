"""Project registration, ACP conversation decisions, and project-bound desktop relay."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch

from starlette.testclient import TestClient
from antigravity_acp import AntigravityChat
from project_setup import NAME
from v6_server import create_app


class Onboarding(unittest.TestCase):
    def test_select_and_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "copied project"
            project.mkdir()
            (project / "PROJECT_CONTEXT.md").write_text("original", encoding="utf8")
            app = create_app(root, hosts_override=dict(codex=True, opencode=True, gemini=True))
            with TestClient(app, base_url="http://127.0.0.1") as client:
                headers = {"x-wb-nonce": app.state.auth_nonce}
                def select():
                    r = client.post("/api/v6/projects/select", headers=headers, json=dict(path=str(project)))
                    self.assertEqual(r.status_code, 200, r.text)
                    headers["X-WB-Project-Epoch"] = str(r.json()["project_epoch"])
                    return r.json()["clients"]
                self.assertEqual(set(select().values()), {"configured"})
                path = project / ".codex/config.toml"
                before = path.read_bytes()
                self.assertEqual(tomllib.loads(before.decode())["mcp_servers"][NAME]["args"][-1], "codex")
                self.assertEqual(json.loads((project/"opencode.json").read_bytes())["mcp"][NAME]["command"][-1], "opencode")
                self.assertEqual(json.loads((project/".gemini/settings.json").read_bytes())["mcpServers"][NAME]["args"][-1], "gemini")
                from project_setup import configure
                calls = []
                def intermittent(target, relative, *args, **kwargs):
                    calls.append(relative)
                    if relative == ".codex/config.toml" and calls.count(relative) == 1:
                        raise PermissionError("busy")
                    if relative == "opencode.json":
                        raise ValueError("invalid")
                    return configure(target, relative, *args, **kwargs)
                with patch("project_setup.configure", side_effect=intermittent):
                    clients = select()
                self.assertEqual(clients["opencode"], "configuration_requires_review")
                self.assertEqual(clients["codex"], clients["gemini"])
                self.assertEqual(clients["gemini"], "configured")
                self.assertEqual(calls.count(".codex/config.toml"), 2)
                self.assertEqual(before, path.read_bytes())
                path.write_bytes(before.replace(b'"codex"', b'"another"'))
                self.assertEqual(select()["codex"], "name_conflict")
                self.assertEqual((project/"PROJECT_CONTEXT.md").read_text(), "original")
                chat_headers = {"x-wb-chat": app.state.chat_key}
                def chat(project_path, action):
                    return client.post("/api/v6/agy/agent", headers=chat_headers,
                                       json=dict(project=str(project_path), action=action))
                self.assertEqual(chat(root / "unregistered", "state").status_code, 409)
                self.assertEqual(chat(root, "state").status_code, 200)
                self.assertEqual(chat(project, "state").json()["topic"], "project")
                self.assertEqual(chat(project, "permission").status_code, 400)
                self.assertEqual(client.get("/api/v6/bootstrap", headers=chat_headers).status_code, 403)

    def test_ask_recovers_handshake_without_replaying_prompt(self):
        from desktop_chat_bridge import ask
        ready = dict(phase="ready", model="chosen", models=[dict(id="chosen")], session="old", topic="task")
        failed = dict(phase="error", error_kind="transport", error="interrupted")
        args = dict(topic="task", model="chosen", text="once")
        with patch("desktop_chat_bridge.request", side_effect=[failed, ready, ready]) as request:
            ask("project", args)
            self.assertEqual([call.args[1] for call in request.call_args_list], ["connect", "connect", "prompt"])
        for state in [dict(failed, retry_after_seconds=30), dict(failed, error_kind="disconnected")]:
            with patch("desktop_chat_bridge.request", return_value=state) as request:
                with self.assertRaisesRegex(ValueError, "interrupted"):
                    ask("project", args)
                self.assertEqual(request.call_count, 1)
        with patch("desktop_chat_bridge.request", side_effect=[ready, OSError("broken")]) as request:
            with self.assertRaises(OSError):
                ask("project", args)
            self.assertEqual(request.call_count, 2)

    def test_transport_cooldown_is_local_and_expires(self):
        from io import StringIO
        with tempfile.TemporaryDirectory() as folder:
            chat = AntigravityChat(folder)
            other = AntigravityChat(folder)
            with patch("antigravity_acp.time.monotonic", return_value=10):
                for _ in range(2):
                    chat.proc = Mock(stdout=StringIO(""))
                    chat.handshaking = True
                    chat.state["phase"] = "connecting"
                    chat.read(chat.proc)
                self.assertEqual(chat.snapshot()["retry_after_seconds"], 30)
                self.assertEqual(other.snapshot()["retry_after_seconds"], 0)
                with self.assertRaisesRegex(ValueError, "冷却"):
                    chat.connect({})
            with patch("antigravity_acp.time.monotonic", return_value=41):
                self.assertEqual(chat.snapshot()["retry_after_seconds"], 0)

    def test_project_discovery_and_bound_task(self):
        with tempfile.TemporaryDirectory() as folder:
            values = {}
            store = Mock()
            store.get_value.side_effect = values.get
            store.set_value.side_effect = values.__setitem__
            chat = AntigravityChat(folder, store)
            # Drive the same callbacks as ACP; skip process launch.
            def begin(**args):
                with patch("antigravity_acp.check_personal_route", side_effect=ValueError("offline")):
                    with self.assertRaisesRegex(ValueError, "offline"):
                        chat.connect(args)
                chat.call = Mock()
                chat.can_load = chat.can_list = True
                chat.authenticated({})
                return chat.call.call_args.args[0]
            self.assertEqual(begin(), "session/list")
            chat.listed(dict(sessions=[dict(cwd=folder, sessionId="old"), dict(cwd=folder+"x", sessionId="foreign")]))
            self.assertEqual(chat.call.call_args.args[0], "session/load")
            chat.opened({})
            self.assertEqual(begin(), "session/load")
            self.assertEqual(begin(topic="other"), "session/new")
            chat.opened(dict(sessionId="second"))
            self.assertEqual(begin(topic="project"), "session/load")
            self.assertEqual(chat.session, "old")
            self.assertEqual(begin(fresh=True), "session/new")
            self.assertEqual(begin(resume_id="foreign"), "session/list")
            chat.listed(dict(sessions=[dict(cwd=folder+"x", sessionId="foreign")]))
            self.assertEqual(chat.state["phase"], "error")


    def test_two_stdio_clients_reach_selected_desktop(self):
        from desktop_chat_bridge import publish
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from v6_server import ServerHandle

        async def check(project, client, env, service):
            args = [str(Path(__file__).with_name("project_connector.py")), "--project", str(project),
                    "serve", "--agent", client]
            async with stdio_client(StdioServerParameters(command=sys.executable, args=args, env=env)) as pipes:
                async with ClientSession(*pipes) as session:
                    await session.initialize()
                    async def call(action, **data):
                        result = await session.call_tool("workbench_antigravity", dict(action=action, **data))
                        self.assertFalse(result.isError, result.content)
                        return result.structuredContent or json.loads(result.content[0].text)

                    async def wait_for(predicate):
                        for _ in range(80):
                            state = await call("state")
                            self.assertNotEqual(state["phase"], "error", state["error"])
                            if predicate(state):
                                return state
                            await asyncio.sleep(.03)
                        self.fail(f"Timed out waiting for ACP state: {state['phase']}")

                    await call("connect")
                    state = await wait_for(lambda s: s["phase"] == "ready")
                    sid = state["session"]
                    args = dict(model="gemini-test", session=sid)
                    await call("model", **args)
                    await wait_for(lambda s: s["phase"] == "ready" and s["model"] == "gemini-test")
                    await call("ask", prompt=client, **args)
                    pending = await wait_for(lambda s: s["permissions"])
                    service.dispatch("POST", "agy/permission", {}, dict(project=str(project), session=sid,
                                     id=pending["permissions"][0]["id"], choice="yes"))
                    state = await wait_for(lambda s: s["phase"] == "ready")
                    self.assertEqual(state["messages"][-1]["text"], "done")
                    users = [m["text"] for m in state["messages"] if m["role"] == "user"]
                    self.assertEqual(users, ["codex"] if client == "codex" else ["codex", "opencode"])
                    result = await session.call_tool("workbench_project_brief", {})
                    self.assertFalse(result.isError)
                    return (result.structuredContent or json.loads(result.content[0].text))["sha256"]

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"LOCALAPPDATA": folder, "PYTHONIOENCODING": "utf-8"}):
            root = Path(folder) / "workspace"
            root.mkdir()
            (root / "PROJECT_CONTEXT.md").write_text("# Demo\n\nShared brief.", encoding="utf8")
            handle = ServerHandle(root).start()
            try:
                publish(handle.port, handle.app.state.chat_key)
                env = {k: os.environ[k] for k in ("SYSTEMROOT", "LOCALAPPDATA", "PYTHONPATH")
                       if k in os.environ}
                env.update(WORKBENCH_MEMORY_HOME=folder, PYTHONUTF8="1",  PYTHONDONTWRITEBYTECODE="1")
                launch = subprocess.Popen
                from test_antigravity_acp import __file__ as peer
                with patch("antigravity_acp.check_personal_route"), patch("antigravity_acp.executable", return_value="agy"), patch(
                        "antigravity_acp.subprocess.Popen",
                        side_effect=lambda args, **kwargs: launch(
                            [sys.executable, "-B", peer, "--peer"] if args[0] == "agy" and "acp" in args else args, **kwargs)):
                    service = handle.app.state.service
                    digest = asyncio.run(check(root, "codex", env, service))
                    self.assertTrue(digest)
                    self.assertEqual(digest, asyncio.run(check(root, "opencode", env, service)))
            finally:
                handle.stop()
