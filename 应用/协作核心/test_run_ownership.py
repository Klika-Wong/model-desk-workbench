"""Two independent desktop services sharing a temporary V6 project."""
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_v6_backend import HOSTS, fake_runner, stage
from v6_runner import RunManager
from v6_server import WorkbenchService
from v6_store import V6Store


def service(root, executor=fake_runner):
    with patch("workspace_hub.import_desktop_projects"):
        return WorkbenchService(root, hosts_override=HOSTS, runner_override=executor)


def owner(root, log, mode, gate, pipe):
    def executor(*args, **kwargs):
        kind = "reviewing" if kwargs.get("read_only") else "running"
        with log.open("a", encoding="utf8") as output:
            output.write(kind + "\n")
        if kind == mode:
            pipe.send(("executing", os.getpid()))
            if not gate.wait(25):
                raise RuntimeError("fixture timed out")
        return fake_runner(*args, **kwargs)
    app = service(root, executor)
    manager = app.context()["runs"]
    rid = manager.create(dict(stages=[stage()], auto_start=False, isolate_worktree=False))["run_id"]
    pipe.send(("id", rid))
    manager.start(rid)
    if mode == "reviewing":
        manager.wait(rid)
        manager.store.upsert_model(dict(host="opencode", model="review/model", enabled=True))
        manager.auto_review(rid, "s1", dict(reviewer_host="opencode", reviewer_model="review/model"))
    result = manager.wait(rid)
    pipe.send(("final", result["state"]))
    app.shutdown()


def contender(root, rid, log, start, release, sender):
    def executor(*args, **kwargs):
        with log.open("a", encoding="utf8") as output:
            output.write("running\n")
        if not release.wait(20):
            raise RuntimeError("fixture timed out")
        return fake_runner(*args, **kwargs)
    app = service(root, executor)
    manager = app.context()["runs"]
    try:
        sender.send("ready")
        if not start.wait(15):
            raise RuntimeError("fixture start timed out")
        try:
            manager.start(rid, "s1")
        except ValueError:
            sender.send("refused")
        else:
            sender.send("started")
            manager.wait(rid)
    finally:
        app.shutdown()
        sender.close()


class RunOwnershipTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.root, self.other, self.log = tmp/"shared", tmp/"second", tmp/"calls.txt"
        self.root.mkdir()
        self.other.mkdir()
        self.ctx = multiprocessing.get_context("spawn")
        self.gate = self.ctx.Event()

    def begin(self, mode):
        recv, sender = self.ctx.Pipe(duplex=False)
        self.addCleanup(recv.close)
        proc = self.ctx.Process(target=owner, args=(self.root, self.log, mode, self.gate, sender))
        proc.start()
        sender.close()
        def cleanup():
            if proc.is_alive():
                self.gate.set()
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join(5)
        self.addCleanup(cleanup)
        self.assertTrue(recv.poll(10))
        label, rid = recv.recv()
        self.assertEqual(label, "id")
        self.assertTrue(recv.poll(10))
        self.assertEqual(recv.recv(), ("executing", proc.pid))
        return rid, proc, recv

    def observer(self):
        def unexpected(*args, **kwargs):
            with self.log.open("a", encoding="utf8") as output:
                output.write("duplicate\n")
            return fake_runner(*args, **kwargs)
        app = service(self.other, unexpected)
        self.addCleanup(app.shutdown)
        return app

    def select(self, app, path):
        app.dispatch("POST", "projects/select", {}, {"path": str(path)})
        return app.context()["runs"]

    def state(self, manager, rid, expected):
        run = manager.store.get_run(rid)
        self.assertEqual((run["state"], run["stages"][0]["state"]), (expected, expected))
        return run["stages"][0]

    def counts(self, mode):
        self.assertEqual(self.log.read_text(encoding="utf8").splitlines(),
                         ["running"] if mode == "running" else ["running", "reviewing"])

    def live(self, mode):
        rid, proc, recv = self.begin(mode)
        other = self.select(self.observer(), self.root)
        self.assertTrue(proc.is_alive())
        self.state(other, rid, mode)
        with self.assertRaises(ValueError):
            other.start(rid, "s1")
        with self.assertRaises(ValueError):
            other.recover(rid, "s1", dict(action="retry", notes="fixture", expected_attempt=1))
        self.state(other, rid, mode)
        self.gate.set()
        self.assertTrue(recv.poll(10))
        self.assertEqual(recv.recv(), ("final", "submitted"))
        proc.join(5)
        self.assertEqual(proc.exitcode, 0)
        self.state(other, rid, "submitted")
        self.counts(mode)

    def test_live_executor(self):
        self.live("running")

    def test_live_reviewer(self):
        self.live("reviewing")

    def crash(self, mode):
        rid, proc, _ = self.begin(mode)
        observer = self.observer()
        proc.terminate()
        proc.join(5)
        self.assertIsNotNone(proc.exitcode)
        self.assertNotEqual(proc.exitcode, 0)
        self.assertEqual(V6Store(self.root, hosts_override=HOSTS).get_run(rid)["state"], mode)
        manager = self.select(observer, self.root)
        s = self.state(manager, rid, "pending_recovery")
        self.assertEqual(s["interrupted_from"], mode)
        self.assertEqual(s["attempt"], 1)
        self.counts(mode)

    def test_executor_process_killed(self):
        self.crash("running")

    def test_reviewer_process_killed(self):
        self.crash("reviewing")

    def test_reopen_cached_project_after_owner_exits(self):
        rid, proc, _ = self.begin("running")
        observer = self.observer()
        manager = self.select(observer, self.root)
        self.state(manager, rid, "running")
        self.select(observer, self.other)
        proc.terminate()
        proc.join(5)
        self.assertFalse(proc.is_alive())
        self.assertIs(self.select(observer, self.root), manager)
        self.assertEqual(self.state(manager, rid, "pending_recovery")["interrupted_from"], "running")
        self.counts("running")

    def test_two_open_instances_start_same_ready_task(self):
        store = V6Store(self.root, hosts_override=HOSTS)
        rid = store.create_run(dict(stages=[stage()], auto_start=False, isolate_worktree=False))["run_id"]
        start = self.ctx.Event()
        workers = []
        try:
            for _ in range(2):
                recv, sender = self.ctx.Pipe(duplex=False)
                self.addCleanup(recv.close)
                proc = self.ctx.Process(target=contender, args=(self.root, rid, self.log, start, self.gate, sender))
                proc.start()
                sender.close()
                workers.append((proc, recv))
            for proc, recv in workers:
                self.assertTrue(recv.poll(10))
                self.assertEqual(recv.recv(), "ready")
            start.set()
            replies = []
            for proc, recv in workers:
                self.assertTrue(recv.poll(10))
                replies.append(recv.recv())
            self.assertCountEqual(replies, ["started", "refused"])
        finally:
            start.set()
            self.gate.set()
            for proc, recv in workers:
                proc.join(10)
                if proc.is_alive():
                    proc.kill()
                    proc.join(5)
        self.assertTrue(all(proc.exitcode == 0 for proc, _ in workers))
        self.assertEqual(store.get_run(rid)["state"], "submitted")
        self.counts("running")

    def test_review_thread_start_failure_releases_slot(self):
        manager = RunManager(V6Store(self.root, hosts_override=HOSTS), runner_override=fake_runner)
        self.addCleanup(manager.shutdown)
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False))["run_id"]
        manager.wait(rid)
        manager.store.upsert_model(dict(host="opencode", model="review/model", enabled=True))
        reviewer = dict(reviewer_host="opencode", reviewer_model="review/model")
        with patch("threading.Thread.start", side_effect=RuntimeError("fixture thread unavailable")):
            with self.assertRaisesRegex(RuntimeError, "fixture thread unavailable"):
                manager.auto_review(rid, "s1", reviewer)
        self.assertEqual(manager.wait(rid)["state"], "submitted")
        manager.auto_review(rid, "s1", reviewer)
        self.assertEqual(manager.wait(rid)["stages"][0]["review"]["verdict"], "accepted")

    def test_stage_finished_after_startup_scan(self):
        store = V6Store(self.root, hosts_override=HOSTS)
        rid = store.create_run(dict(stages=[stage()], auto_start=False))["run_id"]
        def set_state(run, state):
            run["state"] = run["stages"][0]["state"] = state
        store.mutate_run(rid, lambda r: set_state(r, "running"))
        snapshot = store.list_runs()
        store.mutate_run(rid, lambda r: set_state(r, "submitted"))
        with patch.object(store, "list_runs", return_value=snapshot):
            manager = RunManager(store, runner_override=fake_runner)
        self.state(manager, rid, "submitted")


if __name__ == "__main__":
    unittest.main()
