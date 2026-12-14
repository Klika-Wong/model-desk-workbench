"""Real loopback HTTP reads and independent writers on one temporary project."""
from pathlib import Path
from threading import Event
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from model_pool import ModelPoolStore
import test_network_concurrency as network
from v6_store import V6Store


def model(name):
    return dict(id=name, host="local", model=name, tier="local", default_effort="default")


def entry_ids(snapshot):
    return {e["id"] for e in snapshot["pool"]["entries"]}


def await_file(path, process):
    deadline = time.monotonic() + 8
    while not path.exists():
        if process.poll() is not None or time.monotonic() > deadline:
            raise AssertionError("model pool worker did not reach barrier")
        time.sleep(.01)


def peer(root, kind):
    if kind == "legacy":
        legacy = ModelPoolStore(root)
        (root / "held").touch()
        legacy.upsert_entry(dict(id="compat", host="local", native_model="compat", account_ref="default"))
        return
    store = V6Store(root, hosts_override={"local": True})
    with store.pool_guard():
        (root / "held").touch()
        deadline = time.monotonic() + 20
        while not (root / "release").exists():
            if time.monotonic() > deadline:
                raise RuntimeError("test did not release writer")
            time.sleep(.02)
        store.upsert_model(model("peer"))


class PoolConcurrencyTests(unittest.TestCase):
    def setUp(self):
        env = network.NetworkConcurrencyTests()
        env.setUp()
        self.addCleanup(env.doCleanups)
        self.api = env.request
        self.store = env.service.context()["store"]
        self.root = self.store.project
        self.workers = env.workers
        self.rid = self.store.create_run({"stages": [dict(host="local", model="m", prompt="fixture")]})["run_id"]

    def launch(self, kind):
        proc = subprocess.Popen([sys.executable, "-B", __file__, "--peer", str(self.root), kind],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        def finish():
            (self.root / "release").touch()
            self.assertEqual(proc.wait(timeout=10), 0)
        self.addCleanup(finish)
        await_file(self.root / "held", proc)
        return proc

    def reads(self):
        runs = self.workers.submit(self.api, "runs")
        bootstrap = self.workers.submit(self.api, "bootstrap")
        self.assertEqual(runs.result(timeout=1.5)["runs"][0]["run_id"], self.rid)
        snapshot = bootstrap.result(timeout=1.5)
        self.assertEqual(snapshot["runs"][0]["run_id"], self.rid)
        self.assertEqual(snapshot["active_project"]["path"], str(self.root))
        return snapshot

    def test_slow_probe_and_dispatch_recheck_after_model_disabled(self):
        self.store.hosts_override = None
        started, release = Event(), Event()
        def detect():
            started.set()
            if not release.wait(8):
                raise RuntimeError("test did not release probe")
            return {"local": {"installed": True, "efforts": ["default"], "label": "Local"}}
        with patch.object(self.store, "_detect_hosts", side_effect=detect) as scan:
            gate = self.workers.submit(self.store.gate, host="local", model="ds7b-fast:latest", effort="default")
            try:
                self.assertTrue(started.wait(3))
                snapshot = self.reads()
                self.assertTrue(snapshot["pool_refresh_pending"])
                self.assertIsNone(snapshot["hosts"]["local"]["installed"])
                self.assertFalse(next(e for e in snapshot["pool"]["entries"] if e["id"]=="local-ds7b")["dispatch_allowed"])
                self.store.cards.set_card_enabled("local-ds7b", False)
            finally:
                release.set()
            self.assertEqual(gate.result(timeout=3)["reason"], "模型已禁用")
            ready = self.api("bootstrap")
            self.assertFalse(ready["pool_refresh_pending"])
            self.assertTrue(ready["hosts"]["local"]["installed"])
            self.assertFalse(next(e for e in ready["pool"]["entries"] if e["id"]=="local-ds7b")["enabled"])
            self.assertEqual(scan.call_count, 1)

    def test_contending_processes_keep_both_writes_and_task_reads(self):
        first = self.launch("v6")
        entering = Event()
        original = self.store.upsert_model
        def updating(data):
            entering.set()
            return original(data)
        with patch.object(self.store, "upsert_model", updating):
            second = self.workers.submit(self.api, "pool/upsert", model("http"))
            try:
                self.assertTrue(entering.wait(3))
                snapshot = self.reads()
                self.assertTrue(snapshot["pool_refresh_pending"])
                self.assertIn("local-ds7b", entry_ids(snapshot))
                self.assertFalse(second.done())
                opened = self.workers.submit(V6Store, self.root, hosts_override={}).result(timeout=1.5)
                self.assertTrue(opened.display_pool()[2])
            finally:
                (self.root / "release").touch()
            self.assertEqual(first.wait(timeout=6), 0)
            second.result(timeout=6)
        self.assertTrue({"http","peer"} <= entry_ids(self.api("bootstrap")))
        reopened = V6Store(self.root, hosts_override={})
        for rows in (reopened.models.list_entries(), reopened.cards.list_cards()):
            self.assertTrue({"http","peer"} <= {e["id"] for e in rows})

    def test_legacy_writer_cannot_overwrite_v6_projection(self):
        started, release = Event(), Event()
        write = self.store.models._write
        def pause(data):
            started.set()
            if not release.wait(8):
                raise RuntimeError("test did not release projection")
            return write(data)
        with patch.object(self.store.models, "_write", pause):
            first = self.workers.submit(self.store.upsert_model, model("v6"))
            try:
                self.assertTrue(started.wait(3))
                second = self.launch("legacy")
                self.assertNotIn("v6", entry_ids(self.reads()))
                with self.assertRaises(subprocess.TimeoutExpired):
                    second.wait(timeout=.2)
            finally:
                release.set()
            first.result(timeout=6)
            self.assertEqual(second.wait(timeout=6), 0)
        actual = ModelPoolStore(self.root).list_entries()
        self.assertTrue({"v6","compat"} <= {e["id"] for e in actual})

    def test_half_written_projection_is_hidden_and_failure_rolls_back(self):
        entered, release = Event(), Event()
        def fail(card):
            entered.set()
            if not release.wait(8):
                raise RuntimeError("test did not release projection")
            raise ValueError("test rollback")
        with patch.object(self.store.cards, "upsert_card", side_effect=fail):
            writer = self.workers.submit(self.store.upsert_model, model("partial"))
            try:
                self.assertTrue(entered.wait(3))
                self.assertIn("partial", {e["id"] for e in self.store.models.list_entries()})
                self.assertNotIn("partial", entry_ids(self.reads()))
            finally:
                release.set()
            with self.assertRaisesRegex(ValueError, "test rollback"):
                writer.result(timeout=6)
        self.assertNotIn("partial", entry_ids(self.api("bootstrap")))
        self.assertIsNone(self.store.get_value("pool_undo"))

    def test_workflow_view_commit_failure_restores_original_settings(self):
        before = self.store.workflow()
        old_view = self.store.get_value("pool_view")
        with patch.object(self.store, "_commit_pool_view", side_effect=OSError("fixture commit")):
            with self.assertRaisesRegex(OSError, "fixture commit"):
                self.store.save_workflow({"enabled": not before["enabled"]})
        self.assertEqual(self.store.workflow(), before)
        self.assertEqual(self.store.get_value("pool_view"), old_view)
        self.assertIsNone(self.store.get_value("pool_undo"))

    def test_writer_outwaits_old_windows_lock_retry_limit(self):
        proc = self.launch("v6")
        writer = self.workers.submit(self.store.upsert_model, model("waited"))
        try:
            with self.assertRaises(TimeoutError):
                writer.result(timeout=11.5)
            self.assertTrue(self.reads()["pool_refresh_pending"])
        finally:
            (self.root / "release").touch()
        self.assertEqual(proc.wait(timeout=6), 0)
        writer.result(timeout=6)
        self.assertTrue({"waited","peer"} <= entry_ids(self.api("bootstrap")))

    def test_opening_older_project_without_a_published_view_during_write(self):
        first = self.launch("v6")
        with self.store.connect(write=True) as db:
            db.execute("DELETE FROM v6_kv WHERE key='pool_view'")
        try:
            opened = self.workers.submit(V6Store, self.root, hosts_override={}).result(timeout=1.5)
            self.assertEqual(opened.list_runs()[0]["run_id"], self.rid)
            _, pool, pending = opened.display_pool()
            self.assertTrue(pending)
            self.assertEqual(pool["entries"], [])
        finally:
            (self.root / "release").touch()
        self.assertEqual(first.wait(timeout=6), 0)
        _, pool, pending = opened.display_pool()
        self.assertFalse(pending)
        self.assertIn("peer", {e["id"] for e in pool["entries"]})


if __name__ == "__main__":
    if sys.argv[1:2] == ["--peer"]:
        peer(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
