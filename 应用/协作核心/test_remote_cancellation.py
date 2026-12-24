"""Cancellation from another V6 service reaches the worker that owns the run."""
from contextlib import ExitStack
import multiprocessing
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from test_run_ownership import service
from test_v6_backend import fake_runner, stage
import v6_runner


def owner(root, mode, release_other, report):
    child = []
    spawn = v6_runner._spawn
    which = shutil.which
    marker = root / "fixture-child-ready"
    entered = threading.Event()
    other_started = threading.Event()
    other_stopped = []
    signal = []

    def local_cli(command, cwd, env):
        program = "import sys,time;from pathlib import Path;Path(sys.argv[1]).touch();time.sleep(20)"
        proc = spawn([sys.executable, "-u", "-c", program, str(marker)], cwd, env)
        child.append(proc)
        return proc

    def execute(selection, cwd, prompt, emit, cancel, **kw):
        if "fixture-sibling" in prompt:
            other_started.set()
            while not release_other.is_set() and not cancel.wait(.05):
                pass
            other_stopped.append(cancel.is_set())
            return fake_runner(selection, cwd, prompt, emit, cancel, **kw)
        if mode == "review" and not kw.get("read_only"):
            return fake_runner(selection, cwd, prompt, emit, cancel, **kw)
        entered.set()
        if mode == "cli":
            result = v6_runner.StreamingExecutor()(selection, cwd, prompt, emit, cancel, **kw)
            signal.append(cancel.is_set())
            return result
        signal.append(cancel.wait(8))
        return dict(ok=False, cancelled=cancel.is_set(), error="fixture runner returned")

    with ExitStack() as stack:
        stack.enter_context(patch.object(v6_runner, "_spawn", local_cli))
        stack.enter_context(patch("workbench_health.guard_codex"))
        stack.enter_context(patch.object(shutil, "which", lambda name, *a, **kw:
                                         sys.executable if name == "codex.cmd" else which(name, *a, **kw)))
        app = service(root, execute)
        manager = app.context()["runs"]
        try:
            def start(label):
                return manager.create(dict(stages=[stage(prompt=label)], isolate_worktree=False))["run_id"]
            sibling = start("fixture-sibling")
            assert other_started.wait(6)
            rid = start("fixture-target")
            if mode == "review":
                manager.wait(rid)
                manager.store.upsert_model(dict(host="opencode", model="review/model", enabled=True))
                manager.auto_review(rid, "s1", dict(reviewer_host="opencode", reviewer_model="review/model"))
            assert entered.wait(6)
            if mode == "cli":
                deadline = time.monotonic() + 6
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                assert marker.exists() and child[0].poll() is None
            report.send((os.getpid(), rid, sibling))
            final = manager.wait(rid, timeout=28)
            outcomes = [c["result"]["outcome"] for c in manager.store.ledger.export()["calls"]
                        if c["metadata"]["task_id"] == rid + ":s1" and c.get("result")]
            report.send((signal, child[0].poll() if child else None, final, outcomes))
            neighbor = manager.wait(sibling)
            report.send((neighbor["state"], other_stopped))
        finally:
            app.shutdown()
            report.close()


class RemoteCancellationTests(unittest.TestCase):
    def paired(self, mode):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        shared, other = tmp / "shared", tmp / "second"
        shared.mkdir()
        other.mkdir()
        ctx = multiprocessing.get_context("spawn")
        gate = ctx.Event()
        recv, sender = ctx.Pipe(False)
        process = ctx.Process(target=owner, args=(shared, mode, gate, sender))
        process.start()
        sender.close()
        def finish():
            gate.set()
            process.join(2)
            if process.is_alive():
                process.terminate()
                process.join(5)
            recv.close()
        self.addCleanup(finish)
        app = service(other)
        self.addCleanup(app.shutdown)
        self.assertTrue(recv.poll(10))
        pid, rid, sibling = recv.recv()
        self.assertNotEqual(pid, os.getpid())
        app.dispatch("POST", "projects/select", {}, {"path": str(shared)})
        manager = app.context()["runs"]
        reason = "operator cancelled this run"
        start = time.monotonic()
        for _ in range(2):
            response = app.dispatch("POST", "runs/" + rid + "/cancel", {},
                                    {"reason": reason, "expected_project": str(shared)})
            self.assertEqual(response["run"]["state"], "cancelled")
        self.assertTrue(recv.poll(4), "owner did not stop after cancellation committed")
        seen, code, final, outcomes = recv.recv()
        elapsed = time.monotonic() - start
        self.assertEqual(seen, [True])
        if mode == "cli":
            self.assertIsNotNone(code)
            self.assertNotEqual(code, 0)
        self.assertIn("interrupted", outcomes)
        current = manager.store.get_run(rid)
        self.assertEqual((current["state"], current["stages"]), (final["state"], final["stages"]))
        self.assertEqual((final["state"], final["stages"][0]["state"]), ("cancelled", "cancelled"))
        self.assertEqual(final["stages"][0]["error"], reason)
        self.assertEqual(manager.store.get_run(sibling)["state"], "running")
        gate.set()
        self.assertTrue(recv.poll(5))
        self.assertEqual(recv.recv(), ("submitted", [False]))
        process.join(5)
        self.assertEqual(process.exitcode, 0)
        self.assertEqual(manager.store.get_run(sibling)["state"], "submitted")
        if mode == "cli":
            retried = []
            def retry(selection, cwd, prompt, emit, cancel, **kw):
                retried.append(cancel.wait(.45))
                return fake_runner(selection, cwd, prompt, emit, cancel, **kw)
            manager.executor = retry
            manager.recover(rid, "s1", dict(action="retry", notes="explicit retry", expected_attempt=1))
            new = manager.wait(rid)
            self.assertEqual((new["state"], new["stages"][0]["attempt"]), ("submitted", 2))
            self.assertEqual(retried, [False])
        return elapsed

    def test_streaming_cli_stops_and_neighbor_continues(self):
        self.paired("cli")

    def test_review_stops_and_neighbor_continues(self):
        self.paired("review")

    def test_cancellation_before_review_claim_does_not_launch_reviewer(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        app = service(root)
        self.addCleanup(app.shutdown)
        manager = app.context()["runs"]
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False))["run_id"]
        manager.wait(rid)
        other = service(root)
        self.addCleanup(other.shutdown)
        mutate = manager.store.mutate_run
        def cancel_then_claim(*args, **kwargs):
            other.context()["runs"].cancel(rid)
            return mutate(*args, **kwargs)
        with patch.object(manager.store, "mutate_run", side_effect=cancel_then_claim):
            with self.assertRaises(ValueError):
                manager.auto_review(rid, "s1", dict(reviewer_host="opencode", reviewer_model="review/model"))
        run = manager.store.get_run(rid)
        self.assertEqual((run["state"], run["stages"][0]["state"]), ("cancelled", "submitted"))
        self.assertEqual(len(manager.store.ledger.export()["calls"]), 1)

    def test_foreign_signal_during_unrelated_manager_operation(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        entered, stopped = threading.Event(), threading.Event()
        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            entered.set()
            if cancel.wait(6):
                stopped.set()
            return dict(ok=False, cancelled=cancel.is_set(), error="fixture returned")
        first, second = service(root, execute), service(root)
        self.addCleanup(first.shutdown)
        self.addCleanup(second.shutdown)
        manager = first.context()["runs"]
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False))["run_id"]
        self.assertTrue(entered.wait(4))
        with manager.lock:
            second.context()["runs"].cancel(rid)
            self.assertTrue(stopped.wait(2))
        self.assertEqual(manager.wait(rid)["state"], "cancelled")

    def test_failed_cancel_commit_leaves_worker_running(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        entered, release = threading.Event(), threading.Event()
        events = []
        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            events.append(cancel)
            entered.set()
            release.wait(6)
            return fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)
        app = service(root, execute)
        self.addCleanup(app.shutdown)
        self.addCleanup(release.set)
        manager = app.context()["runs"]
        rid = manager.create(dict(stages=[stage()], isolate_worktree=False))["run_id"]
        self.assertTrue(entered.wait(4))
        with patch.object(manager.store, "mutate_run", side_effect=sqlite3.OperationalError("fixture commit failed")):
            with self.assertRaises(sqlite3.OperationalError):
                manager.cancel(rid)
        self.assertFalse(events[0].is_set())
        self.assertEqual(manager.store.get_run(rid)["state"], "running")
        release.set()
        self.assertEqual(manager.wait(rid)["state"], "submitted")


if __name__ == "__main__":
    unittest.main()
