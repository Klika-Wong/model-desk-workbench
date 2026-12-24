"""Batch 1 regressions using fictional projects and no provider calls."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import unittest

from shared_memory import pinned_context
import test_v6_backend as fixtures
from test_v6_backend import stage, fake_runner
from memory_flow import MemoryFlow


class Batch1Boundaries(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.V6BackendTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root

    def test_memory_mutation_stays_with_origin_after_project_switch(self):
        other = self.root.parent / "second-project"
        other.mkdir()
        for project in (self.root, other):
            (project / "AGENTS.md").write_text("# Release notes\n\nKeep fictional notes short.\n", encoding="utf-8")
        client, app = self.fixture.client()
        with client:
            def post(route, **body):
                return client.post("/api/v6/" + route, json=body)

            def load_pending(project):
                response = post("memory/import-agents", project=str(project), paths=["AGENTS.md"])
                self.assertTrue(response.json()["ok"], response.text)
                rows = client.get("/api/v6/memory?stage=candidate").json()["entries"]
                return rows[0]["id"]

            entry_id = load_pending(self.root)
            selected = post("projects/select", path=str(other)).json()
            self.assertTrue(selected["ok"])
            stale_read = client.get("/api/v6/memory?view=list")
            self.assertEqual(stale_read.status_code, 409)
            client.headers["X-WB-Project-Epoch"] = str(selected["project_epoch"])
            self.assertEqual(load_pending(other), entry_id)
            mutation = dict(action="confirm", entry_id=entry_id)
            stale = post("memory/mutate", project=str(self.root), **mutation)
            self.assertEqual(stale.status_code, 409, stale.text)
            self.assertEqual(post("memory/mutate", **mutation).status_code, 409)
            for project in (self.root, other):
                entry = app.state.service.context(project)["store"].memory.get_entry(entry_id)
                self.assertEqual(entry["stage"], "candidate")
            response = post("memory/mutate", project=str(other), **mutation)
            self.assertTrue(response.json()["ok"], response.text)
            self.assertEqual(response.json()["entries"][0]["stage"], "active")

    def test_restore_old_pending_event_remains_pending_and_uninjected(self):
        flow = MemoryFlow(self.root)
        pending = flow.append_event("user", "propose", "fact", {"body": "rule pending"})["entry_id"]
        active = flow.append_event("user", "propose", "fact", {"body": "rule approved"})["entry_id"]
        flow.append_event("user", "confirm", "fact", {}, entry_id=active)
        for entry_id in (pending, active):
            flow.append_event("user", "pin", "fact", {}, entry_id=entry_id)
            flow.append_event("user", "discard", "fact", {}, entry_id=entry_id)
            flow.append_event("user", "discard", "fact", {}, entry_id=entry_id)
            flow.append_event("user", "restore", "fact", {}, entry_id=entry_id)

        # Re-create the old derived-cache signature and bad projection, without editing history.
        flow.rebuild_index()
        files = sorted(flow.events_dir.glob("*.jsonl"))
        original = {path.name: path.read_bytes() for path in files}
        stamp = [flow.get_settings()["retention_days"]]
        for path in files:
            stat = path.stat()
            stamp.append([path.name, stat.st_size, stat.st_mtime_ns, stat.st_ino])
        with closing(sqlite3.connect(flow.index_path)) as db, db:
            db.execute("UPDATE shared_cache_v1 SET signature=?", (json.dumps(stamp),))
            db.execute("UPDATE entries SET stage='active' WHERE entry_id=?", (pending,))
        restarted = MemoryFlow(self.root)
        entries = {entry["id"]: entry for entry in restarted.indexed_entries()[1]}
        self.assertEqual(entries[pending]["stage"], "candidate")
        self.assertEqual(entries[active]["stage"], "active")
        self.assertEqual([item["id"] for item in pinned_context(restarted)], [active])
        self.assertEqual(original, {path.name: path.read_bytes() for path in files})
        # A later real confirmation should still advance the same entry.
        restarted.append_event("user", "confirm", "fact", {}, entry_id=pending)
        self.assertEqual({item["id"] for item in pinned_context(restarted)}, {pending, active})

    def test_discarded_shared_worktree_is_historical_only(self):
        self.fixture.init_git()

        def fake(selection, cwd, prompt, emit, cancel_event, **kwargs):
            (cwd / "artifact.txt").write_text("isolated fixture\n", encoding="utf-8")
            return fake_runner(selection, cwd, prompt, emit, cancel_event, **kwargs)

        manager = self.fixture.manager(fake)
        rid = manager.create(dict(stages=[stage(), stage("s2")], isolate_worktree=True))["run_id"]
        prepared = manager.wait(rid)
        self.assertEqual([s["state"] for s in prepared["stages"]], ["submitted", "submitted"])
        old_worktree = Path(prepared["worktree_path"])
        closed = manager.verdict(rid, "s1", dict(action="reject", discard_worktree=True))
        self.assertTrue(closed["worktree_closed"])
        self.assertFalse(old_worktree.exists())
        (self.root / "artifact.txt").write_text("different regular working copy\n", encoding="utf-8")
        archived = manager.diff(rid, "artifact.txt")
        self.assertIn("isolated fixture", archived["diff"])
        self.assertEqual(archived["content"], "")
        for action in (lambda: manager.verdict(rid, "s2", dict(action="accept")),
                       lambda: manager.verdict(rid, "s2", dict(action="reject")),
                       lambda: manager.auto_review(rid, "s2", dict(reviewer_host="opencode", reviewer_model="fake")),
                       lambda: manager.recover(rid, "s1", dict(action="retry", notes="明确重做", expected_attempt=1))):
            with self.assertRaisesRegex(ValueError, "已关闭"):
                action()
        self.assertEqual(manager.store.get_run(rid), closed)
        self.assertEqual(len(manager.store.ledger.export()["calls"]), 2)

    def test_reject_with_no_worktree_keeps_explicit_retry_available(self):
        manager = self.fixture.manager()
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False))["run_id"]
        manager.wait(rid)
        rejected = manager.verdict(rid, "s1", dict(action="reject", discard_worktree=True))
        self.assertFalse(rejected.get("worktree_closed", False))
        manager.recover(rid, "s1", dict(action="retry", notes="明确重做", expected_attempt=1))
        retried = manager.wait(rid)
        self.assertEqual(retried["state"], "submitted")
        self.assertEqual(retried["stages"][0]["attempt"], 2)
        self.assertEqual(len(manager.store.ledger.export()["calls"]), 2)
