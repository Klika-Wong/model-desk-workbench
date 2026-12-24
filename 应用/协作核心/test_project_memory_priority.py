"""Local regression coverage for project memory priority; no gateway/model calls."""
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from project_connector import Exchange, serve
import project_memory_priority as priority


class PriorityTests(unittest.TestCase):
    def test_all_three_client_guides_determine_global_state(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self.assertFalse(priority.enabled(project))
            self.assertTrue(priority.change(project, True))
            (project / "CLAUDE.md").unlink()
            self.assertFalse(priority.enabled(project))
            status = priority.priority_status(project)
            self.assertEqual(status["state"], "partial")
            self.assertEqual(status["clients"]["CLAUDE.md"], "disabled")
            self.assertEqual(status["clients"]["AGENTS.md"], "enabled")
            self.assertTrue(priority.change(project, True))
            self.assertEqual(priority.priority_status(project)["state"], "enabled")
            self.assertFalse(priority.change(project, False))
            self.assertEqual(priority.priority_status(project)["state"], "disabled")

    def test_edited_marker_does_not_report_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            original = project / "GEMINI.md"
            original.write_bytes(b"user rules")
            priority.change(project, True)
            contents = original.read_bytes().replace(priority.GUIDE.encode(), b"edited")
            original.write_bytes(contents)
            self.assertFalse(priority.enabled(project))
            status = priority.priority_status(project)
            self.assertEqual(status["clients"]["GEMINI.md"], "needs_review")
            self.assertEqual(status["state"], "partial")
            with self.assertRaises(ValueError):
                priority.change(project, False)
            self.assertEqual(original.read_bytes(), contents)

    def test_unreadable_guide_is_needs_review(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            priority.change(project, True)
            inaccessible = project / "CLAUDE.md"
            read_bytes = Path.read_bytes

            def guarded_read(path, *args, **kwargs):
                if path == inaccessible:
                    raise PermissionError("fictional denied read")
                return read_bytes(path, *args, **kwargs)

            with patch.object(Path, "read_bytes", guarded_read):
                status = priority.priority_status(project)
                self.assertEqual(status["state"], "partial")
                self.assertEqual(status["clients"]["CLAUDE.md"], "needs_review")
                with self.assertRaises(PermissionError):
                    priority.change(project, False)

    def test_unsafe_file_type_is_needs_review(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "CLAUDE.md").mkdir()
            self.assertEqual(priority.priority_status(project)["clients"]["CLAUDE.md"],
                             "needs_review")
            with self.assertRaises(ValueError):
                priority.change(project, True)
            self.assertFalse((project / "AGENTS.md").exists())


class LiveConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_mcp_connection_reads_current_state(self):
        from mcp.server.fastmcp import FastMCP

        # Capture the genuine SDK server rather than starting a stdio transport;
        # unrelated gateway discovery and tool binding are stubbed.
        stubs = {
            "agent_memory": types.SimpleNamespace(
                validate_agent_id=lambda *args: None,
                bind_memory_tools=lambda *args: None),
            "magpie_tools": types.SimpleNamespace(bind=lambda *args: None),
            "claude_connection": types.SimpleNamespace(
                desktop_gateway=lambda: {"available": False}),
        }
        def start(project):
            servers = []
            with patch.object(FastMCP, "run", lambda self, **kw: servers.append(self)):
                serve(Exchange(project))
            return servers[0]

        async def read(server):
            response = await server.call_tool("workbench_connection", {})
            if isinstance(response, tuple):
                return response[1]
            return json.loads(response[0].text)

        with tempfile.TemporaryDirectory() as directory, patch.dict("sys.modules", stubs):
            project = Path(directory)
            server = start(project)
            self.assertFalse((await read(server))["project_memory_priority"])
            priority.change(project, True)
            result = await read(server)
            self.assertTrue(result["project_memory_priority"])
            self.assertTrue(result["project_memory_priority_reconnect_required"])
            enabled_server = start(project)
            self.assertFalse((await read(enabled_server))["project_memory_priority_reconnect_required"])
            (project / "GEMINI.md").unlink()
            result = await read(enabled_server)
            self.assertFalse(result["project_memory_priority"])
            self.assertEqual(result["project_memory_priority_status"]["state"], "partial")
            self.assertTrue(result["project_memory_priority_reconnect_required"])
            priority.change(project, False)
            result = await read(enabled_server)
            self.assertFalse(result["project_memory_priority"])
            self.assertEqual(result["project_memory_priority_status"]["state"], "disabled")
            self.assertTrue(result["project_memory_priority_reconnect_required"])
            self.assertFalse((await read(start(project)))["project_memory_priority_reconnect_required"])

    async def test_linked_guide_does_not_break_mcp_start_or_read(self):
        from mcp.server.fastmcp import FastMCP
        stubs = {
            "agent_memory": types.SimpleNamespace(
                validate_agent_id=lambda *args: None, bind_memory_tools=lambda *args: None),
            "magpie_tools": types.SimpleNamespace(bind=lambda *args: None),
            "claude_connection": types.SimpleNamespace(
                desktop_gateway=lambda: {"available": False}),
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict("sys.modules", stubs):
            root = Path(directory)
            project = root / "project"
            project.mkdir()
            outside = root / "sentinel.txt"
            outside.write_bytes(b"unrelated sentinel")
            linked = project / "CLAUDE.md"
            try:
                linked.symlink_to(outside)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            reads = []
            read_bytes = Path.read_bytes

            def guarded_read(path, *args, **kwargs):
                if path in (outside, linked):
                    reads.append(path)
                    raise AssertionError("must not read linked target")
                return read_bytes(path, *args, **kwargs)

            servers = []
            with patch.object(Path, "read_bytes", guarded_read):
                with patch.object(FastMCP, "run", lambda self, **kw: servers.append(self)):
                    serve(Exchange(project))
                response = await servers[0].call_tool("workbench_connection", {})
                result = response[1] if isinstance(response, tuple) else json.loads(response[0].text)
                self.assertFalse(result["project_memory_priority"])
                self.assertEqual(result["project_memory_priority_status"]["state"], "partial")
                self.assertEqual(result["project_memory_priority_status"]["clients"]["CLAUDE.md"],
                                 "needs_review")
                with self.assertRaises(ValueError):
                    priority.change(project, True)
            self.assertEqual(reads, [])
            self.assertEqual(outside.read_bytes(), b"unrelated sentinel")
            self.assertTrue(linked.is_symlink())
            self.assertFalse((project / "AGENTS.md").exists())
            self.assertFalse((project / "GEMINI.md").exists())


if __name__ == "__main__":
    unittest.main()
