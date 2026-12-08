"""Context archive: lossless recall, scope isolation, status accounting, MCP registration.

All fixtures live in temporary directories. No real model or Gateway is called.
"""
import json
from pathlib import Path
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from context_archive import ContextArchive  # noqa: E402
from memory_flow import MemoryFlowError  # noqa: E402


class ContextArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()
        self.archive = ContextArchive(self.project)

    def test_verbatim_recall_and_source_chain(self):
        originals = ["第一行\n保留空格 与\n换行", "第二段 · 逐字", "third\tblock"]
        ids = [self.archive.capture(text)["id"] for text in originals]
        for block_id, text in zip(ids, originals):
            expanded = self.archive.expand(block_id)
            self.assertEqual(expanded["content"], text)
            self.assertEqual(expanded["tier"], 0)
        summary = "压缩摘要：三段原文哈希不在摘要内"
        compressed = self.archive.compress(ids, summary)
        self.assertEqual(compressed["tier"], 1)
        self.assertEqual(compressed["source_ids"], ids)
        tree = self.archive.expand(compressed["id"], recursive=True)
        self.assertEqual(tree["content"], summary)
        self.assertEqual([node["content"] for node in tree["sources"]], originals)

    def test_status_counts_mixed_archive_versions_and_embedded_nul(self):
        text = "原文\0🙂"
        original = self.archive.capture(text, task_id="one")["id"]
        with self.archive._connect() as db:
            db.execute("ALTER TABLE blocks DROP COLUMN char_count")
        archive = ContextArchive(self.project)
        summary = "合并🙂"
        archive.compress([original], summary, task_id="one")
        archive.capture("另一个项目任务", task_id="two")
        status = archive.status(task_id="one")
        self.assertEqual(status["total_chars"], len(text) + len(summary))
        self.assertEqual(status["sources"], [original])
        self.assertEqual(status["total_blocks"], 2)
        self.assertEqual(status["tier_counts"], {0: 1, 1: 1, 2: 0, 3: 0})

    def test_tier_boundaries_zero_through_three(self):
        current = self.archive.capture("root")["id"]
        self.assertEqual(self.archive.expand(current)["tier"], 0)
        for expected_tier in (1, 2, 3):
            current = self.archive.compress([current], f"摘要T{expected_tier}")["id"]
            self.assertEqual(self.archive.expand(current)["tier"], expected_tier)
        with self.assertRaises(MemoryFlowError):
            self.archive.compress([current], "超出层级")
        st = self.archive.status()
        self.assertEqual(st["tier_counts"], {0: 1, 1: 1, 2: 1, 3: 1})

    def test_task_session_scope_isolation_blocks_cross_read(self):
        a = self.archive.capture("A-secret-text", task_id="task-a", session_id="s1")["id"]
        b = self.archive.capture("B-secret-text", task_id="task-b", session_id="s1")["id"]
        other_session = self.archive.capture("C-session-text", task_id="task-a", session_id="s2")["id"]
        self.assertEqual(
            [m["id"] for m in self.archive.search("secret-text", task_id="task-a", session_id="s1")], [a]
        )
        self.assertEqual([m["id"] for m in self.archive.search("secret-text", task_id="task-b")], [b])
        with self.assertRaises(MemoryFlowError):
            self.archive.expand(b, task_id="task-a", session_id="s1")
        with self.assertRaises(MemoryFlowError):
            self.archive.expand(other_session, task_id="task-a", session_id="s1")
        scoped = self.archive.status(task_id="task-a", session_id="s1")
        self.assertEqual(scoped["total_blocks"], 1)
        self.assertEqual(scoped["tier_counts"][0], 1)
        self.assertEqual(self.archive.status(task_id="task-a")["total_blocks"], 2)
        with self.assertRaises(MemoryFlowError):
            self.archive.compress([a, b], "跨任务压缩", task_id="task-a")

    def test_bad_ids_and_invalid_scope_raise(self):
        for bad in ("", "short", "z" * 33, None, 123):
            with self.subTest(bad=bad), self.assertRaises(MemoryFlowError):
                self.archive.expand(bad)
        with self.assertRaises(MemoryFlowError):
            self.archive.expand("f" * 32)
        with self.assertRaises(MemoryFlowError):
            self.archive.capture("x", task_id="  ")
        with self.assertRaises(MemoryFlowError):
            self.archive.search("x", limit=0)
        with self.assertRaises(MemoryFlowError):
            self.archive.compress([], "summary")

    def test_expansion_node_limit(self):
        sources = [self.archive.capture(f"原文{i}")["id"] for i in range(100)]
        compressed = self.archive.compress(sources, "一百块摘要")["id"]
        with self.assertRaises(MemoryFlowError):
            self.archive.expand(compressed, recursive=True)
        self.assertEqual(self.archive.expand(compressed)["content"], "一百块摘要")

    def test_status_characters_are_not_tokens(self):
        self.archive.capture("abcd")  # 4 chars
        child = self.archive.capture("child")
        self.archive.compress([child["id"]], "摘要")
        st = self.archive.status()
        self.assertEqual(st["total_blocks"], 3)
        self.assertEqual(st["total_chars"], len("abcd") + len("child") + len("摘要"))
        self.assertEqual(st["tier_counts"], {0: 2, 1: 1, 2: 0, 3: 0})
        self.assertEqual(st["token_quality"], "unknown")
        self.assertNotIn("tokens", st)
        self.assertNotIn("token_count", st)
        self.assertIn(child["id"], st["sources"])
        self.assertEqual(st["project"], str(self.archive.root))

    def test_project_isolation(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        own = self.archive.capture("只在A")["id"]
        self.assertEqual(ContextArchive(other).status()["total_blocks"], 0)
        with self.assertRaises(MemoryFlowError):
            ContextArchive(other).expand(own)

    def test_mcp_registration_and_call_through_fake_server(self):
        """Register tools via a fake FastMCP; call them without a real server process."""
        from unittest.mock import patch
        import project_connector

        registered = {}

        class FakeServer:
            def __init__(self, *args, **kwargs):
                pass

            def tool(self):
                def decorator(fn):
                    registered[fn.__name__] = fn
                    return fn
                return decorator

            def run(self, transport="stdio"):
                pass

        exchange = project_connector.Exchange(self.project)
        with patch("mcp.server.fastmcp.FastMCP", FakeServer):
            project_connector.serve(exchange)
        expected = {
            "workbench_context_capture", "workbench_context_compress",
            "workbench_context_search", "workbench_context_expand",
            "workbench_context_status",
        }
        self.assertTrue(expected.issubset(registered), registered.keys())
        block = registered["workbench_context_capture"]("MCP 原文", task_id="mcp-task")
        self.assertEqual(block["task_id"], "mcp-task")
        status = registered["workbench_context_status"](task_id="mcp-task")
        self.assertEqual(status["token_quality"], "unknown")
        self.assertEqual(status["total_blocks"], 1)
        found = registered["workbench_context_search"]("MCP", task_id="mcp-task")
        self.assertEqual(len(found), 1)
        expanded = registered["workbench_context_expand"](block["id"], task_id="mcp-task")
        self.assertEqual(expanded["content"], "MCP 原文")
        self.assertEqual(
            registered["workbench_context_status"](task_id="another-task")["total_blocks"], 0
        )
        with self.assertRaises(MemoryFlowError):
            registered["workbench_context_expand"](block["id"], task_id="another-task")

    def test_exchange_project_binding_in_tool_bodies(self):
        """Registered tools use the bound exchange.project, never a caller path."""
        from unittest.mock import patch
        import project_connector

        captured = []

        class FakeServer:
            def __init__(self, *args, **kwargs):
                pass

            def tool(self):
                def decorator(fn):
                    captured.append(fn)
                    return fn
                return decorator

            def run(self, transport="stdio"):
                pass

        exchange = project_connector.Exchange(self.project)
        with patch("mcp.server.fastmcp.FastMCP", FakeServer):
            project_connector.serve(exchange)
        status_fn = next(fn for fn in captured if fn.__name__ == "workbench_context_status")
        direct = ContextArchive(str(exchange.project)).status()
        self.assertEqual(status_fn()["project"], direct["project"])
        self.assertEqual(status_fn()["project"], str(self.archive.root))
        self.assertTrue(str(exchange.project) in direct["project"])


if __name__ == "__main__":
    unittest.main()
