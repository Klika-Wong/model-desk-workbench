"""Controller-owned checks beyond executor tests: actual MCP round trip and identity."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from project_connector import ConnectorError, Exchange


class IndependentAcceptance(unittest.TestCase):
    def test_copied_database_cannot_be_used_by_another_project(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder).resolve() / "a", Path(folder).resolve() / "b"
            a.mkdir()
            b.mkdir()
            first = Exchange(a)
            (b / ".workbench-connector").mkdir()
            shutil.copyfile(first.database, b / ".workbench-connector" / "exchange.sqlite3")
            with self.assertRaises(ConnectorError):
                Exchange(b)

    def test_storage_hardlink_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            storage = root / ".workbench-connector"
            storage.mkdir()
            ordinary = root / "ordinary.txt"
            ordinary.write_text("preserved", encoding="utf-8")
            (storage / "exchange.sqlite3").hardlink_to(ordinary)
            with self.assertRaises(ConnectorError):
                Exchange(root)
            self.assertEqual(ordinary.read_text(encoding="utf-8"), "preserved")

    def test_mcp_claim_submit_and_controller_review(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        def payload(response):
            self.assertFalse(response.isError, response)
            return response.structuredContent or json.loads(response.content[0].text)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root / "app.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            (root / "PROJECT_CONTEXT.md").write_text("# Fixture\n\nShort context.\n\n## Pointers\n### match: VALUE\n- app.py\n", encoding="utf-8")
            controller = Exchange(root)
            task = controller.enqueue("MCP roundtrip", "Change VALUE", ["app.py"], ["VALUE is 2"])
            params = StdioServerParameters(command=sys.executable, args=[
                str(Path(__file__).with_name("project_connector.py")),
                "--project", str(root), "serve"], env={"PYTHONUTF8": "1", "WORKBENCH_HOME": str(root)})

            async def scenario():
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        names = {tool.name for tool in (await session.list_tools()).tools}
                        expected = {
                            "workbench_status", "workbench_get",
                            "workbench_connection", "workbench_handbook", "workbench_task_handoff",
                            "workbench_invocations", "workbench_skill_catalog", "workbench_shared_catalog",
                            "workbench_opencode",
                            "workbench_claim", "workbench_submit", "workbench_project_brief",
                            "workbench_context_plan", "workbench_context_read",
                            "workbench_context_window", "workbench_reference_read",
                            "workbench_knowledge_search", "workbench_memory_search", "workbench_memory_propose", "workbench_memory_feed",
                            "workbench_context_capture", "workbench_context_compress",
                            "workbench_context_search", "workbench_context_expand", "workbench_context_status",
                        }
                        if os.name == "nt":
                            expected.update({
                                "workbench_workbuddy_models", "workbench_workbuddy_ask",
                                "workbench_magpie_skills", "workbench_magpie_set_skill",
                                "workbench_magpie_image_status", "workbench_magpie_draw", "workbench_magpie_image_result",
                            })
                        self.assertEqual(names, expected)
                        from knowledge_library import KnowledgeLibrary
                        library = KnowledgeLibrary(root)
                        library.dispatch("POST", "save", dict(title="Fixture", text="紫杉回执"))
                        denied = await session.call_tool("workbench_knowledge_search", {"query":"回执"})
                        self.assertTrue(denied.isError)
                        library.dispatch("POST", "settings", dict(folder=str(root / "personal"), agentAccess=True, _project=str(root)))
                        library.dispatch("POST", "save", dict(title="Fixture", text="紫杉回执"))
                        found = payload(await session.call_tool("workbench_knowledge_search", {"query":"回执"}))
                        self.assertIn("紫杉回执", found["sources"][0]["text"])
                        brief = payload(await session.call_tool("workbench_project_brief", {}))
                        self.assertEqual(brief["summary"], "Short context.")
                        self.assertNotIn("content", brief)
                        self.assertEqual(brief["project"], str(root))
                        plan = payload(await session.call_tool("workbench_context_plan", {"task_id":task["id"]}))
                        self.assertEqual(len(plan["sources"]), 1)
                        selected = plan["sources"][0]
                        loaded = payload(await session.call_tool("workbench_context_read", {
                            "task_id":task["id"], "source":selected["path"],
                            "source_sha256":selected["sha256"], "brief_sha256":plan["brief_sha256"]}))
                        self.assertEqual(loaded["text"], source.read_bytes().decode("utf-8"))
                        self.assertTrue(loaded["read_id"])
                        claimed = payload(await session.call_tool("workbench_claim", {
                            "task_id": task["id"], "worker": "independent-fixture"}))
                        source.write_text("VALUE = 2\n", encoding="utf-8")
                        submitted = payload(await session.call_tool("workbench_submit", {
                            "task_id": task["id"], "claim": claimed["claim"], "summary": "VALUE updated"}))
                        self.assertEqual(submitted["state"], "review")
                        self.assertIsNone(submitted["review"])

            asyncio.run(scenario())
            self.assertEqual(source.read_text(encoding="utf-8"), "VALUE = 2\n")
            reviewed = controller.review(task["id"], "accepted", "Independently read VALUE = 2")
            self.assertEqual(reviewed["state"], "accepted")


if __name__ == "__main__":
    unittest.main()
