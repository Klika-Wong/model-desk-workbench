"""Regression checks for scoped notes, compact feeds and pinned context."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from agent_memory import client_store
from memory_flow import MemoryFlow, MemoryFlowError
from shared_memory import pinned_context, PINNED_BODY_CHARS


class ContextFlowTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.m = MemoryFlow(self.root)
        self.m.settings["version_control"] = "none"

    def add(self, i):
        return self.m.append_event("a" if i % 2 else "b", "propose", "fact", {"text": str(i)})

    def test_indexed_interleaved_logs_and_acknowledgement(self):
        with patch.object(self.m, "_load_events", side_effect=AssertionError("full scan")):
            for i in range(6):
                self.add(i)
            first = self.m.feed("read", advance=False, limit=3)
            self.assertEqual([e["seq"] for e in first["events"]], [1,2,3])
            self.assertTrue(first["has_more"])
            self.assertNotIn("items", first)
            self.add(7)
            ack = self.m.feed("read", limit=20, through_seq=first["next_cursor"])
            self.assertEqual(ack["cursor"], 3)
            self.assertEqual(ack["count"], 3)
        other = MemoryFlow(self.root)
        self.assertEqual(other.feed("read", limit=3)["cursor"], 6)
        self.assertFalse(other.feed("read", limit=3)["has_more"])
        self.assertEqual(other.feed("read")["items"], [])
        self.assertEqual(len(other.feed("other")["items"]), 7)
        for limit in [False,0,-1,101]:
            with self.assertRaises(MemoryFlowError):
                other.feed("read", limit=limit)

    def test_external_replacement_and_bad_log_leave_cursor_intact(self):
        self.add(1)
        log = next(self.m.events_dir.glob("*.jsonl"))
        event = self.m.feed("r",limit=4)["events"][0]
        log.write_text("{bad}\n",encoding="utf8")
        with self.assertRaises(MemoryFlowError):
            self.m.feed("r",limit=4)
        event["seq"] = 4
        log.write_text(json.dumps(event),encoding="utf8")
        self.add(3)
        page = self.m.feed("r",limit=3)
        self.assertEqual(page["previous_cursor"],1)
        self.assertEqual([x["seq"] for x in page["events"]],[4,5])
        self.assertEqual(len(self.m._load_events()),2)

    def test_scopes_and_legacy_notes(self):
        with patch.dict(os.environ, WORKBENCH_MEMORY_HOME=str(self.root)):
            for invalid in ["", "../bad", "a/b", "B", "a"*49]:
                with self.assertRaises(ValueError):
                    client_store(self.root, "codex", invalid)
            paths = [client_store(self.root, client, agent).root for client,agent in
                     [("codex",None),("codex","dev"),("codex","review"),("claude","dev")]]
            self.assertEqual(len(set(paths)),4)
            self.assertEqual(paths[0],client_store(self.root,"codex").root)

    def test_pinned_summary_budget_preserves_sources(self):
        raw = [dict(id=str(i),title="same",body="x"*500+str(i)) for i in range(4)]
        raw.append(dict(raw[1],id="dup"))
        self.add(1)
        with patch.object(self.m, "indexed_entries", return_value=({},raw)):
            values = pinned_context(self.m)
        self.assertEqual(len(values),4)
        self.assertEqual(values[1]["also_ids"],["dup"])
        self.assertTrue(all(v["truncated"] and v["body"] for v in values))
        self.assertEqual(sum(len(v["body"]) for v in values),PINNED_BODY_CHARS)

    @unittest.skipUnless(os.getenv("RUN_MCP_STDIO"), "requires local stdio")
    def test_distinct_agents_over_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from project_setup import connector
        from test_project_connector import make_project

        project = make_project(self.root)
        async def visit(agent, write=False):
            conf = connector(project, "codex", agent)
            params = StdioServerParameters(**conf, env={"PYTHONUTF8":"1",
                "WORKBENCH_MEMORY_HOME":str(self.root),"PYTHONPATH":os.pathsep.join(sys.path)})
            async with stdio_client(params) as (r,w), ClientSession(r,w) as session:
                await session.initialize()
                async def call(tool, **args):
                    reply = await session.call_tool("workbench_"+tool, args)
                    self.assertFalse(reply.isError,tool)
                    return reply.structuredContent or json.loads(reply.content[0].text)
                self.assertEqual((await call("connection"))["agent_id"],agent)
                if write:
                    await call("private_note",title="synthetic",body="example")
                    await call("memory_propose",actor="codex",kind="fact",title="common",body="change")
                note = await call("private_recall",query="synthetic")
                page = await call("memory_feed",reader_id="queue",limit=1)
                self.assertNotIn("items",page)
                return note["total"],page["count"]
        async def check():
            self.assertEqual(await visit("developer",True),(1,1))
            self.assertEqual(await visit("reviewer"),(0,1))
            self.assertEqual(await visit(None),(0,1))
            self.assertEqual(await visit("developer"),(1,0))
        asyncio.run(check())
