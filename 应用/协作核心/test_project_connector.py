"""Independent targeted tests for project_connector.py.

Coverage
--------
* Exchange lifecycle with ordinary temporary source files:
  enqueue -> claim -> submit (must stop at "review") -> review.
* Stale baseline is refused at claim time.
* File changed after submit is refused at acceptance time.
* Wrong claim is refused.
* Two threads racing for one queued task: exactly one wins atomically.
* Official MCP SDK client (ClientSession over stdio_client) against
  ``project_connector.py serve``: initialize / list_tools / workbench_status.
  The tool list must not expose enqueue/review.  No network, no real model.

All project state lives in a per-test temporary directory; no production
records are touched.  Run with::

    python -m unittest test_project_connector -v      (cwd = 协作核心/)
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import evidence  # noqa: E402
import project_connector  # noqa: E402
from project_connector import ConnectorError, Exchange  # noqa: E402


SOURCE = "def add(a, b):\n    return a + b\n"


def make_project(root: Path) -> Path:
    """Create a throwaway project with ordinary source files."""
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text(SOURCE, encoding="utf-8")
    (root / "README.md").write_text("# scratch project\n", encoding="utf-8")
    return root


def make_exchange(root: Path) -> Exchange:
    return Exchange(str(root))


def enqueue(exchange: Exchange):
    return exchange.enqueue(
        title="scratch task",
        goal="exercise the exchange lifecycle",
        files=["src/app.py", "README.md"],
        acceptance=["tests pass"],
    )


class ProjectConnectorCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_project(Path(self._tmp.name).resolve())
        self.exchange = make_exchange(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def test_lifecycle_stops_at_review(self):
        task = enqueue(self.exchange)
        self.assertEqual(task["state"], "queued")
        self.assertIsNone(task["worker"])

        claimed = self.exchange.claim(task["id"], "worker-1")
        self.assertEqual(claimed["state"], "running")
        self.assertEqual(claimed["worker"], "worker-1")
        claim = claimed["claim"]
        self.assertTrue(claim)

        submitted = self.exchange.submit(task["id"], claim, "done")
        # Submission must never auto-accept.
        self.assertEqual(submitted["state"], "review")
        self.assertEqual(submitted["result"]["summary"], "done")
        self.assertIsNone(submitted["review"])

        # A second submit with the same (now stale) claim is refused.
        with self.assertRaises(ConnectorError):
            self.exchange.submit(task["id"], claim, "done again")

        reviewed = self.exchange.review(task["id"], "accepted", "independent check")
        self.assertEqual(reviewed["state"], "accepted")
        self.assertEqual(reviewed["review"]["verdict"], "accepted")

        # Terminal state: no further claim or review.
        with self.assertRaises(ConnectorError):
            self.exchange.claim(task["id"], "worker-2")
        with self.assertRaises(ConnectorError):
            self.exchange.review(task["id"], "blocked", "late")

    def test_blocked_review_keeps_files_untouched(self):
        task = enqueue(self.exchange)
        claim = self.exchange.claim(task["id"], "worker-1")["claim"]
        self.exchange.submit(task["id"], claim, "done")
        # Even after files change, "blocked" does not verify the manifest.
        (self.root / "src" / "app.py").write_text("changed\n", encoding="utf-8")
        blocked = self.exchange.review(task["id"], "blocked", "needs rework")
        self.assertEqual(blocked["state"], "blocked")

    def test_list_and_get(self):
        task = enqueue(self.exchange)
        listed = self.exchange.list_tasks()
        self.assertEqual([item["id"] for item in listed], [task["id"]])
        self.assertEqual(listed[0]["title"], "scratch task")
        with self.assertRaises(ConnectorError):
            self.exchange.get("0" * 32)

    # ------------------------------------------------------------------ #
    # refusals
    # ------------------------------------------------------------------ #
    def test_stale_baseline_refused_at_claim(self):
        task = enqueue(self.exchange)
        (self.root / "src" / "app.py").write_text("def add(a, b):\n    return b + a\n",
                                                 encoding="utf-8")
        with self.assertRaises(ConnectorError):
            self.exchange.claim(task["id"], "worker-1")
        # Still queued after the refused claim.
        self.assertEqual(self.exchange.get(task["id"])["state"], "queued")

    def test_file_changed_after_submit_refused_accepted(self):
        task = enqueue(self.exchange)
        claim = self.exchange.claim(task["id"], "worker-1")["claim"]
        self.exchange.submit(task["id"], claim, "done")
        (self.root / "README.md").write_text("# tampered\n", encoding="utf-8")
        with self.assertRaises(ConnectorError):
            self.exchange.review(task["id"], "accepted", "looks fine")
        # Must still be awaiting review, not silently accepted.
        self.assertEqual(self.exchange.get(task["id"])["state"], "review")

    def test_wrong_claim_refused(self):
        task = enqueue(self.exchange)
        real_claim = self.exchange.claim(task["id"], "worker-1")["claim"]
        with self.assertRaises(ConnectorError):
            self.exchange.submit(task["id"], "not-the-claim", "done")
        self.assertEqual(self.exchange.get(task["id"])["state"], "running")
        # The real claim still works afterwards.
        self.assertEqual(self.exchange.submit(task["id"], real_claim, "done")["state"], "review")

    def test_submit_before_claim_refused(self):
        task = enqueue(self.exchange)
        with self.assertRaises(ConnectorError):
            self.exchange.submit(task["id"], "whatever", "done")

    def test_review_before_submit_refused(self):
        task = enqueue(self.exchange)
        with self.assertRaises(ConnectorError):
            self.exchange.review(task["id"], "accepted", "premature")
        self.exchange.claim(task["id"], "worker-1")
        with self.assertRaises(ConnectorError):
            self.exchange.review(task["id"], "accepted", "still running")

    def test_enqueue_rejects_bad_input(self):
        with self.assertRaises(ConnectorError):
            self.exchange.enqueue("t", "g", [], ["ok"])          # no files
        with self.assertRaises(ConnectorError):
            self.exchange.enqueue("t", "g", ["src/app.py"], [])  # no acceptance
        with self.assertRaises(ConnectorError):
            self.exchange.enqueue(" ", "g", ["src/app.py"], ["ok"])
        with self.assertRaises(evidence.EvidenceError):
            self.exchange.enqueue("t", "g", ["missing.py"], ["ok"])

    # ------------------------------------------------------------------ #
    # concurrency
    # ------------------------------------------------------------------ #
    def test_two_threads_race_single_winner(self):
        task = enqueue(self.exchange)
        barrier = threading.Barrier(2)
        outcomes = []
        lock = threading.Lock()

        def contender(name):
            barrier.wait(timeout=10)
            try:
                result = self.exchange.claim(task["id"], name)
                outcome = ("won", name, result["claim"], result["worker"])
            except ConnectorError as exc:
                outcome = ("lost", name, type(exc).__name__, None)
            with lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=contender, args=(name,))
                   for name in ("alpha", "beta")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
            self.assertFalse(thread.is_alive(), "claim thread did not finish")

        self.assertEqual(len(outcomes), 2)
        winners = [item for item in outcomes if item[0] == "won"]
        losers = [item for item in outcomes if item[0] == "lost"]
        self.assertEqual(len(winners), 1, outcomes)
        self.assertEqual(len(losers), 1, outcomes)

        final = self.exchange.get(task["id"])
        self.assertEqual(final["state"], "running")
        self.assertEqual(final["worker"], winners[0][1])
        self.assertEqual(final["claim"], winners[0][2])

    def test_claim_records_exactly_one_running_row(self):
        """Cross-check the SQLite row count directly for the race outcome."""
        task = enqueue(self.exchange)
        errors = []

        def contender(name):
            try:
                self.exchange.claim(task["id"], name)
            except ConnectorError as exc:
                errors.append(exc)

        threads = [threading.Thread(target=contender, args=(f"w{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        db = sqlite3.connect(self.exchange.database)
        try:
            rows = db.execute("SELECT COUNT(*) FROM tasks WHERE id=? AND state='running'",
                              (task["id"],)).fetchone()[0]
        finally:
            db.close()
        self.assertEqual(rows, 1)
        self.assertEqual(len(errors), 3)

    # ------------------------------------------------------------------ #
    # storage isolation
    # ------------------------------------------------------------------ #
    def test_storage_lives_only_under_project(self):
        task = enqueue(self.exchange)
        self.assertEqual(self.exchange.directory.parent, self.root)
        self.assertTrue(self.exchange.database.exists())
        with self.exchange.connect() as db:
            meta = db.execute("SELECT project FROM meta").fetchone()[0]
        self.assertEqual(meta, str(self.root))
        # A second Exchange over the same project reuses its database.
        self.assertEqual(make_exchange(self.root).get(task["id"])["id"], task["id"])
        # Manifests are derived from the temp project, never a fixed location.
        self.assertEqual(task["body"]["baseline"]["project"]["path"], str(self.root))

    def test_exchange_rejects_missing_or_nondir_project(self):
        with self.assertRaises(ConnectorError):
            Exchange(str(self.root / "does-not-exist"))
        with self.assertRaises(ConnectorError):
            Exchange(str(self.root / "src" / "app.py"))


class AuxiliaryContractCase(unittest.TestCase):
    """Invariants other tests rely on (guards against silent drift)."""

    def test_optional_reference_lookup_is_bounded_and_skips_details(self):
        from project_resources import reference_examples, skill_catalog
        from skill_sharing import manage
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            library = base / "library"
            skill = library / "workbench-reference"
            index = skill / "references/index.json"
            index.parent.mkdir(parents=True)
            (skill / "SKILL.md").write_text("fixture", encoding="utf8")
            (skill / "references/one.md").write_text("private example details", encoding="utf8")
            project = base / "example"
            project.mkdir()
            cases = [dict(start=str(i), end="goal", shortcut="example", tags=["用量", tag],
                          detail="references/one.md") for i, tag in enumerate(["a", "b", "handoff"])]
            with patch("skill_sharing.LIBRARY", library):
                self.assertEqual(reference_examples("missing"), [])
                index.write_text(json.dumps(cases), encoding="utf8")
                self.assertEqual(skill_catalog(project, home=base)[0]["name"], "workbench-reference")
                hints = reference_examples("用量 HANDOFF")
                self.assertEqual([h["start"] for h in hints], ["2", "0"])
                self.assertEqual(set(hints[0]), {"start","end","shortcut","detail"})
                self.assertEqual(reference_examples("无关"), [])
                manage(project, str(skill / "SKILL.md"), "codex", "share")
                self.assertTrue((project / ".codex/skills/workbench-reference/references/one.md").is_file())
                index.write_text("[" + " " * 33000 + "]", encoding="utf8")
                self.assertEqual(reference_examples(), [])
                index.write_text("broken", encoding="utf8")
                self.assertEqual(reference_examples(), [])

    def test_evidence_manifest_roundtrip_on_temp_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp).resolve())
            manifest = evidence.build_manifest(str(root), ["src/app.py", "README.md"])
            self.assertTrue(evidence.verify_manifest(str(root), manifest)["ok"])
            (root / "README.md").write_text("changed\n", encoding="utf-8")
            self.assertFalse(evidence.verify_manifest(str(root), manifest)["ok"])


@unittest.skipUnless(
    os.environ.get("RUN_MCP_STDIO") == "1",
    "MCP unverified here; run with RUN_MCP_STDIO=1 in an environment with the official mcp SDK",
)
class McpStdioCase(unittest.TestCase):
    """Drive the real stdio server with the official MCP SDK client."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_project(Path(self._tmp.name).resolve())
        self.exchange = make_exchange(self.root)
        self.task = enqueue(self.exchange)

    def tearDown(self):
        self._tmp.cleanup()

    def _run_client(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        script = str(HERE / "project_connector.py")
        params = StdioServerParameters(
            command=sys.executable,
            args=[script, "--project", str(self.root), "serve"],
            env={"PYTHONPATH": str(HERE), "PYTHONUTF8": "1"},
        )

        async def scenario():
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    tools = await session.list_tools()
                    for name, key in (("workbench_skill_catalog", "skills"), ("workbench_invocations", "calls")):
                        result = await session.call_tool(name, {})
                        self.assertFalse(result.isError, name)
                        payload = result.structuredContent or json.loads(result.content[0].text)
                        self.assertEqual(payload["project"], str(self.root))
                        self.assertIsInstance(payload[key], list)
                        self.assertNotIn("examples", payload)
                    result = await session.call_tool("workbench_skill_catalog", {"query": "参考 用量"})
                    self.assertFalse(result.isError)
                    payload = result.structuredContent or json.loads(result.content[0].text)
                    self.assertLessEqual(len(payload["examples"]), 2)
                    self.assertEqual(payload["skills"], [])
                    status = await session.call_tool("workbench_status", {})
                    return init, tools, status

        return asyncio.run(scenario())

    def test_memory_partitions_across_stdio_clients(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        other = Path(self._tmp.name) / "other"
        other.mkdir()

        async def visit(project, name, write=False):
            params = StdioServerParameters(command=sys.executable,
                args=[str(HERE / "project_connector.py"), "--project", str(project), "serve", "--agent", name],
                env={"PYTHONUTF8": "1", "WORKBENCH_MEMORY_HOME": self._tmp.name})
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()

                async def call(tool, **args):
                    try:
                        result = await asyncio.wait_for(client.call_tool(tool, args), timeout=20)
                    except TimeoutError:
                        self.fail(f"{tool} timed out for {name}")
                    self.assertFalse(result.isError, tool)
                    return result.structuredContent or json.loads(result.content[0].text)

                if write:
                    await call("workbench_private_note", title="draft", body="local")
                    await call("workbench_memory_propose", actor=name, title="decision", body="team", kind="fact")
                private = await call("workbench_private_recall", query="draft")
                shared = await call("workbench_memory_search", query="decision", stage="")
                public = await call("workbench_shared_catalog", scope="public")
                self.assertEqual(public["tree"]["children"], [])
                return private["total"], shared["total"]

        async def scenario():
            self.assertEqual(await visit(self.root, "codex", write=True), (1, 1))
            self.assertEqual(await visit(self.root, "workbuddy"), (0, 1))
            self.assertEqual(await visit(other, "codex"), (0, 0))
            self.assertEqual(await visit(self.root, "codex"), (1, 1))

        asyncio.run(scenario())

    def test_handshake_tools_and_status(self):
        init, tools, status = self._run_client()
        self.assertIsNotNone(getattr(init, "serverInfo", None))
        names = sorted(tool.name for tool in tools.tools)
        self.assertIn("workbench_status", names)
        self.assertIn("workbench_opencode", names)
        for forbidden in ("enqueue", "review"):
            self.assertNotIn(forbidden, names)

        payload = status.structuredContent or json.loads(status.content[0].text)
        self.assertEqual(payload["project"], str(self.root))
        self.assertEqual(payload["conversation_wakeup"], False)
        self.assertEqual(payload["acceptance"], "controller_only")
        self.assertEqual(payload["opencode"]["identity"], "native_session")
        self.assertFalse(payload["opencode"]["prompt"])
        self.assertEqual([item["id"] for item in payload["tasks"]], [self.task["id"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
