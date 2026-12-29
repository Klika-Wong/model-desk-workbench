"""Exercise the desktop server without Qt, real client profiles or model calls."""
import asyncio
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import desktop_chat_bridge
import first_use
import harness_keys
from v6_server import ServerHandle


@unittest.skipUnless(sys.platform == "darwin", "macOS temporary-directory aliases")
class MacPathTests(unittest.TestCase):
    def test_default_temp_and_tmp_share_project_identity_with_the_physical_path(self):
        from memory_flow import _validated_project
        from pool_import import _validated_pool_root
        from project_connector import Exchange
        from workspace_tree import _validate_root
        from worktree_runner import _validate_dir, remove_workspace_root, WorktreeError, workspace_directory_index

        for parent in (None, "/tmp"):
            with self.subTest(parent=parent), tempfile.TemporaryDirectory(dir=parent) as temp:
                project = Path(temp) / "项目 A"
                project.mkdir()
                physical = project.resolve(strict=True)
                for validate in (_validated_project, _validated_pool_root, _validate_root, _validate_dir):
                    self.assertEqual(validate(project), physical)
                self.assertEqual(Exchange(project).database, Exchange(physical).database)
                self.assertTrue(workspace_directory_index(project)[physical]["primary"])
                with self.assertRaises(WorktreeError):
                    remove_workspace_root(physical, project)

    def test_user_links_alias_roots_and_parent_traversal_stay_blocked(self):
        from memory_flow import _validated_project
        from pool_import import _validated_pool_root
        from project_connector import Exchange
        from system_paths import normalize_system_prefix
        from workspace_tree import _validate_root
        from worktree_runner import _validate_dir

        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            folder = Path(temp)
            self.assertEqual(normalize_system_prefix(folder), folder.resolve())
            (folder / "actual" / "nested").mkdir(parents=True)
            link = folder / "link"
            link.symlink_to(folder / "actual", target_is_directory=True)
            with patch.object(Exchange, "_paths", side_effect=AssertionError("unexpected storage access")):
                for bad in (link, link / "nested", folder / "actual" / "..", Path("/tmp"), Path("/var")):
                    for validate in (_validated_project, _validated_pool_root, _validate_root, _validate_dir, Exchange):
                        with self.subTest(path=bad, validator=validate), self.assertRaises(ValueError):
                            validate(bad)
            self.assertFalse((folder / "actual" / ".workbench-connector").exists())
            with patch.object(Path, "readlink", return_value=Path("private/unexpected")):
                self.assertEqual(normalize_system_prefix(folder), folder)
                with self.assertRaises(ValueError):
                    _validated_project(folder)


@unittest.skipIf(os.name == "nt", "Windows has a separate desktop ticket suite")
class PortableDesktopTests(unittest.TestCase):
    def setUp(self):
        # macOS temporary directories may be reached through /var -> /private/var.
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.home / "临时项目 A"
        self.project.mkdir()
        env = {
            "HOME": str(self.home), "PATH": os.defpath,
            "CODEX_HOME": str(self.home / ".codex"), "WORKBENCH_HOME": str(self.project)
        }
        if "TMPDIR" in os.environ:
            env["TMPDIR"] = os.environ["TMPDIR"]
        self.enterContext(patch.dict(os.environ, env, clear=True))

    def start(self):
        self.server = ServerHandle(self.project, desktop_chat=True, hosts_override={},
                                   sessions_root=self.home / "sessions").start()
        self.addCleanup(self.server.stop)
        deadline = time.monotonic() + 8
        while self.server.thread.is_alive() and not self.server.server.started and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.server.server.started)

    def request(self, path, *, body=None, auth=True):
        conn = HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            headers = {"X-WB-Nonce": self.server.auth_nonce} if auth else {}
            conn.request("POST" if body is not None else "GET", path,
                         json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_real_server_serves_desktop_without_publishing_windows_ticket(self):
        with patch.object(desktop_chat_bridge, "publish", side_effect=AssertionError("unexpected DPAPI")):
            self.start()
            self.assertEqual(self.server.socket.getsockname()[0], "127.0.0.1")
            self.assertFalse(self.server.app.state.service.manages_desktop_services)
            self.assertFalse(desktop_chat_bridge.ticket_path().exists())
            self.assertEqual(self.request("/api/v6/bootstrap", auth=False)[0], 403)
            status, page = self.request("/")
            self.assertEqual(status, 200)
            self.assertIn(b"window.__WB_BOOTSTRAP__", page)
            scripts = re.findall(rb'src="[.]?(/assets/[^"]+\.js)"', page)
            self.assertTrue(scripts, "expected the bundled V6 application")
            self.assertEqual(self.request(scripts[0].decode())[0], 200)
            status, data = self.request("/api/v6/bootstrap?view=summary")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data)["active_project"]["path"], str(self.project))
            self.assertEqual(json.loads(data)["runs"], [])
            self.server.stop()
            self.assertFalse(self.server.thread.is_alive())
            self.assertEqual(self.server.socket.fileno(), -1)

    def test_unsupported_features_fail_before_any_profile_write(self):
        self.start()
        settings = dict(mode="direct", port=7897, gateway=False)
        path = "/api/v6/network/settings"
        self.assertEqual(self.request(path, body=settings)[0], 200)
        for route, body in ((path, dict(settings, gateway=True)),
                            ("/api/v6/network/compatible/start", {}),
                            ("/api/v6/workspace/resources/magpie", {}),
                            ("/api/v6/network/compatible", {"kind": "local", "key": "synthetic"}),
                            ("/api/v6/network/harness-keys", dict(host="claude", mode="manual", key="synthetic"))):
            with self.subTest(route=route):
                status, data = self.request(route, body=body)
                self.assertEqual(status, 400)
                self.assertIn("Windows", json.loads(data)["error"])
                self.assertNotIn(b"synthetic", data)
        self.assertEqual(first_use.network_state(), (settings, ""))
        self.assertFalse(harness_keys._path("claude").exists())
        self.assertFalse((first_use.settings_dir() / "compatible-endpoint.json").exists())
        with self.assertRaisesRegex(ValueError, "Windows"):
            desktop_chat_bridge.request(self.project, "state", {})

    def test_setup_omits_windows_registration_and_magpie_model_listing(self):
        self.start()
        with patch("claude_connection.shutil") as lookup, patch("desktop_routes._command") as command:
            status, data = self.request("/api/v6/memory/setup", body={"project": str(self.project)})
            self.assertEqual(status, 200, data)
            self.assertEqual(json.loads(data)["clients"]["claude-code"], "unsupported_platform")
            lookup.which.assert_not_called()
            for path in ("network/antigravity/models", "network/client-models"):
                status, data = self.request("/api/v6/" + path)
                self.assertEqual(status, 400)
                self.assertIn("Windows", json.loads(data)["error"])
            command.assert_not_called()

    def test_guidance_commands_run_from_a_project_with_spaces_and_quotes(self):
        project = self.home / "测试 A'B $HOME"
        project.mkdir()
        original = "# 项目说明\n"
        guide = project / "AGENTS.md"
        guide.write_text(original, encoding="utf8")
        text = first_use.guidance(project, [])
        self.assertNotIn("PowerShell", text)
        self.assertNotIn("python.exe", text)

        def run(action):
            command, = (line for line in text.splitlines() if line.endswith(" " + action))
            result = subprocess.run(["/bin/sh", "-c", command], cwd=project, capture_output=True,
                                    timeout=15, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        self.assertEqual(run("inspect")["project"], str(project))
        self.assertEqual(guide.read_text(encoding="utf8"), original)
        self.assertEqual(run("connect")["claude-code"], "unsupported_platform")
        content = guide.read_text(encoding="utf8")
        self.assertTrue(content.startswith(original))
        self.assertIn("workbench_project_brief", content)
        self.assertNotIn("workbench_antigravity", content)

    def test_terminals_never_substitute_another_shell(self):
        self.start()
        with patch("v6_runner.shutil.which", return_value=None), patch("v6_runner._spawn") as spawn:
            for shell, reason in (("powershell", "PowerShell 未安装"), ("isolated_cmd", "Windows")):
                with self.subTest(shell=shell):
                    status, response = self.request("/api/v6/terminal/exec",
                                                    body={"command": "echo fixture", "shell": shell})
                    self.assertEqual(status, 400)
                    self.assertIn(reason, json.loads(response)["error"])
            spawn.assert_not_called()

    def test_bound_stdio_reports_only_available_tools(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).with_name("project_connector.py")), "--project",
                  str(self.project), "serve", "--agent", "codex"],
            cwd=self.project,
            env={"WORKBENCH_MEMORY_HOME": str(self.home), "PYTHONUTF8": "1"},
        )

        async def inspect():
            async with stdio_client(params) as pipes, ClientSession(*pipes) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                self.assertIn("workbench_private_note", names)
                self.assertIn("workbench_claim", names)
                self.assertNotIn("workbench_antigravity", names)
                self.assertFalse(any(n.startswith(("workbench_magpie_", "workbench_workbuddy_")) for n in names))
                connection = await session.call_tool("workbench_connection", {})
                self.assertFalse(connection.isError)
                data = connection.structuredContent or json.loads(connection.content[0].text)
                self.assertEqual(data["project"], str(self.project))
                self.assertEqual(data["workbuddy_gateway"]["state"], "unsupported_platform")
                for key in ("workbuddy_discovery", "magpie_skills", "magpie_image"):
                    self.assertNotIn(key, data)
                status = await session.call_tool("workbench_status", {})
                self.assertFalse(status.isError)
                capabilities = status.structuredContent or json.loads(status.content[0].text)
                self.assertFalse(capabilities["conversation_wakeup"])
                self.assertEqual(capabilities["model_switch"], "manual")

        asyncio.run(asyncio.wait_for(inspect(), timeout=20))

    def test_imported_gateway_setting_is_inactive_without_rewriting_file(self):
        prefs = first_use.settings_dir() / "network.json"
        settings = dict(mode="direct", port=7897, gateway=True)
        first_use.write_json(prefs, settings)
        current, warning = first_use.network_state()
        self.assertEqual(current, dict(settings, gateway=False))
        self.assertIn("Windows", warning)
        self.assertEqual(json.loads(prefs.read_bytes()), settings)
