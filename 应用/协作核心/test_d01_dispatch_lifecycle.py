"""D01 lifecycle tests with isolated projects and simulated adapters."""
import hashlib
import threading
import unittest
from unittest.mock import patch

import test_v6_backend as fixtures
from v6_runner import RunManager, StreamingExecutor


class DispatchLifecycle(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.V6BackendTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def create(self, manager, paths, *, auto_start=True):
        return manager.create(dict(stages=[fixtures.stage(expected_artifacts=paths),
                                           fixtures.stage("s2", "s1")],
                                   auto_start=auto_start, isolate_worktree=False))["run_id"]

    @staticmethod
    def action(mode="submit", attempt=1):
        return dict(action=mode, expected_attempt=attempt, notes="核对临时项目")

    def test_cancellation_during_artifact_snapshot_never_enters_adapter(self):
        from datetime import datetime
        from task_benefit import estimate
        from usage_atlas import usage_atlas
        store = self.fixture.store
        store.save_workflow(dict(enforce_model_call_limit=True, max_model_calls=1))
        entered, release = threading.Event(), threading.Event()
        calls = []
        proof = self.fixture.root / "proof.txt"
        proof.write_bytes(b"unchanged")
        snapshot = RunManager._artifacts_before

        def paused_snapshot(root, paths):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("snapshot fixture stalled")
            return snapshot(root, paths)

        def execute(*args, **kwargs):
            calls.append(1)
            return fixtures.fake_runner(*args, **kwargs)

        manager = self.fixture.manager(execute)
        with patch.object(RunManager, "_artifacts_before", side_effect=paused_snapshot):
            rid = self.create(manager, ["proof.txt"])
            try:
                self.assertTrue(entered.wait(10))
                staged = self.fixture.store.get_run(rid)["stages"][0]
                self.assertEqual(staged["state"], "running")
                manager.cancel(rid)
            finally:
                release.set()
            stopped = manager.wait(rid)
        self.assertEqual(calls, [], "adapter must not be invoked after cancellation was recorded")
        self.assertEqual([s["state"] for s in stopped["stages"]], ["cancelled", "cancelled"])
        self.assertEqual(proof.read_bytes(), b"unchanged")
        with self.assertRaisesRegex(ValueError, "派发"):
            manager.recover(rid, "s1", self.action())
        with self.assertRaisesRegex(ValueError, "只能验收"):
            manager.verdict(rid, "s1", {"action": "accept"})
        reserved, = self.fixture.store.ledger.export()["calls"]
        actual = next(obs for obs in reserved["result"]["observations"] if obs["metric"] == "requests")
        self.assertEqual(actual["value"], 0)
        day = datetime.now(fixtures.ZONE).date().isoformat()
        project = str(self.fixture.root)
        for view in ("", "contributions", "hours"):
            with self.subTest(view=view):
                report = usage_atlas([dict(path=project, name="fixture")],
                                     dict(project=project, day=day, month=day[:7], view=view))
                self.assertEqual(report["projects"][0]["status"], "ready")
                self.assertEqual((report["projects"][0]["days"], report["hours"], report["calls"]),
                                 ([], [], []))
        with self.subTest(view="benefit"):
            self.assertEqual(estimate(store, rid)["calls"], 0)
        with self.subTest(view="calendar"):
            self.assertEqual(store.usage_calendar(int(day[:4]), int(day[5:7]))["total_records"], 0)
        with self.subTest(view="workflow"):
            self.assertEqual(store.today_usage()["today_calls_actual"], 0)
        next_id = self.create(manager, [])
        self.assertEqual(manager.wait(next_id)["state"], "submitted")
        self.assertEqual(calls, [1])
        self.assertEqual(store.today_usage()["today_calls_actual"], 1)

    def test_other_manager_can_stop_reserved_native_turn_before_watcher_poll(self):
        entered, release = threading.Event(), threading.Event()
        snapshot = RunManager._artifacts_before

        def paused_snapshot(root, paths):
            entered.set()
            if not release.wait(10):
                raise TimeoutError("snapshot fixture stalled")
            return snapshot(root, paths)

        manager = self.fixture.manager(StreamingExecutor())
        stopper = self.fixture.manager()
        with patch.object(RunManager, "_watch_cancellations", return_value=None), \
                patch.object(RunManager, "_artifacts_before", side_effect=paused_snapshot), \
                patch.object(StreamingExecutor, "__call__", side_effect=fixtures.fake_runner) as executor:
            rid = self.create(manager, ["proof.txt"])
            try:
                self.assertTrue(entered.wait(10))
                stopper.cancel(rid)
                self.assertFalse(manager.cancel_events[rid].is_set())
            finally:
                release.set()
            self.assertEqual(manager.wait(rid)["state"], "cancelled")
            executor.assert_not_called()
        with self.fixture.store.connect() as db:
            statuses = db.execute("SELECT status FROM task_dialogue_turns WHERE task=?", (rid + ":s1",))
            self.assertEqual([row["status"] for row in statuses], ["not_sent"])
        with self.assertRaisesRegex(ValueError, "派发"):
            stopper.recover(rid, "s1", self.action())

    def test_native_implementation_retry_requires_the_matching_interrupted_turn(self):
        prompts = []

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            prompts.append((prompt, kwargs["resume_id"]))
            kwargs["on_native_session"]("fixture-session")
            kwargs["on_handoff"]()
            if len(prompts) == 1:
                return dict(ok=False, result_unknown=True, error="simulated disconnect")
            return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)

        manager = self.fixture.manager(StreamingExecutor())
        with patch.object(StreamingExecutor, "__call__", side_effect=execute):
            rid = self.create(manager, [])
            stopped = manager.wait(rid)
            self.assertEqual(stopped["state"], "pending_recovery")
            with self.fixture.store.connect() as db:
                turn_id = db.execute("SELECT id FROM task_dialogue_turns WHERE task=? AND role='implement' "
                                     "AND status='unknown'", (rid + ":s1",)).fetchone()[0]
            retry = self.action("retry")
            for stale in (retry, dict(retry, confirmed_turn_id="not-this-turn")):
                with self.assertRaisesRegex(ValueError, "核对"):
                    manager.recover(rid, "s1", stale)
                self.assertEqual(manager.wait(rid), stopped)
            self.assertEqual(len(prompts), 1)
            self.assertEqual(stopped["stages"][0]["unresolved_turn_id"], turn_id)
            manager.recover(rid, "s1", dict(retry, confirmed_turn_id=turn_id))
            result = manager.wait(rid)
            self.assertEqual(result["state"], "submitted")
            self.assertEqual(result["stages"][0]["attempt"], 2)
            self.assertNotIn("unresolved_turn_id", result["stages"][0])
            self.assertEqual(len(prompts), 2)
            self.assertIn("工作台上下文变化", prompts[1][0])
            self.assertEqual(prompts[1][1], "fixture-session")
            with self.assertRaises(ValueError):
                manager.recover(rid, "s1", dict(retry, confirmed_turn_id=turn_id))
            self.assertEqual(len(prompts), 2)

    def test_delayed_prior_callback_and_repeated_retry_do_not_advance_attempt(self):
        callbacks = []
        entered, release = threading.Event(), threading.Event()
        calls = []

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            calls.append(1)
            callbacks.append(kwargs["on_handoff"])
            if len(calls) == 2:
                entered.set()
                if not release.wait(10):
                    raise TimeoutError("second-attempt fixture stalled")
            return dict(ok=False, result_unknown=True, error="simulated disconnect")

        first = self.fixture.manager(execute)
        rid = self.create(first, ["proof.txt"])
        stopped = first.wait(rid)["stages"][0]
        self.assertEqual(stopped["state"], "pending_recovery")
        second = self.fixture.manager(execute)
        second.recover(rid, "s1", self.action("retry"))
        try:
            self.assertTrue(entered.wait(10))
            before = self.fixture.store.get_run(rid)["stages"][0]
            self.assertEqual(before["attempt"], 2)
            self.assertNotEqual(before["dispatch_receipt"]["call_id"], stopped["call_id"])
            callbacks[0]()
            callbacks[0]()
            self.assertEqual(self.fixture.store.get_run(rid)["stages"][0]["dispatch_receipt"],
                             before["dispatch_receipt"])
            with self.assertRaises(ValueError):
                first.recover(rid, "s1", self.action("retry"))
        finally:
            release.set()
        second.wait(rid)
        with self.assertRaisesRegex(ValueError, "轮次"):
            first.recover(rid, "s1", self.action("retry"))
        with self.assertRaisesRegex(ValueError, "派发"):
            second.recover(rid, "s1", self.action(attempt=2))
        self.assertEqual(len(self.fixture.store.ledger.export()["calls"]), 2)
        self.assertEqual(calls, [1, 1])
        self.assertEqual(self.fixture.store.get_run(rid)["stages"][1]["state"], "waiting")

    def recover_two_outputs(self, *, remove_second=False):
        root = self.fixture.root
        (root / "a.txt").write_bytes(b"old a")
        (root / "b.txt").write_bytes(b"unchanged b")
        calls = []

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            calls.append(1)
            if len(calls) > 1:
                return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)
            kwargs["on_handoff"]()
            (cwd / "a.txt").write_bytes(b"new a")
            if remove_second:
                (cwd / "b.txt").unlink()
            return dict(ok=False, result_unknown=True, error="simulated interrupt")

        manager = self.fixture.manager(execute)
        rid = self.create(manager, ["a.txt", "b.txt"])
        stopped = manager.wait(rid)
        self.assertEqual(stopped["state"], "pending_recovery")
        return root, calls, manager, rid, stopped

    def test_other_manager_cancel_during_recovery_preserves_cancelled_state(self):
        for action in ("retry", "submit"):
            with self.subTest(action=action):
                _, calls, manager, rid, _ = self.recover_two_outputs()
                other = self.fixture.manager()
                diff = manager.diff

                def cancel_after_snapshot(*args, **kwargs):
                    evidence = diff(*args, **kwargs)
                    other.cancel(rid)
                    return evidence

                with patch.object(manager, "diff", side_effect=cancel_after_snapshot):
                    with self.assertRaisesRegex(ValueError, "刷新"):
                        manager.recover(rid, "s1", self.action(action))
                self.assertEqual(manager.wait(rid)["state"], "cancelled")
                self.assertEqual(calls, [1])
                self.assertEqual(self.fixture.store.get_run(rid)["stages"][0].get("attempt", 1), 1)
                # A fresh explicit recovery is still allowed.
                manager.recover(rid, "s1", self.action(action))
                self.assertEqual(manager.wait(rid)["state"], "submitted")
                self.assertEqual(len(calls), 2 if action == "retry" else 1)

    def test_cancel_during_verdict_cannot_change_stage_or_discard_files(self):
        other = self.fixture.manager()
        for action, discard in (("accept", False), ("reject", False), ("reject", True)):
            with self.subTest(action=action, discard=discard):
                manager = self.fixture.manager()
                rid = self.create(manager, [])
                self.assertEqual(manager.wait(rid)["state"], "submitted")
                if discard:
                    self.fixture.store.mutate_run(rid, lambda r: r.update(worktree_path=str(self.fixture.root)))
                diff = manager.diff

                def cancel_after_snapshot(*args, **kwargs):
                    evidence = diff(*args, **kwargs)
                    other.cancel(rid)
                    return evidence

                with patch.object(manager, "diff", side_effect=cancel_after_snapshot), \
                        patch("v6_runner.worktree_runner.discard_worktree") as remove:
                    with self.assertRaisesRegex(ValueError, "刷新"):
                        manager.verdict(rid, "s1", dict(action=action, discard_worktree=discard))
                    remove.assert_not_called()
                result = self.fixture.store.get_run(rid)
                self.assertEqual(result["state"], "cancelled")
                self.assertEqual([s["state"] for s in result["stages"]], ["submitted", "cancelled"])

    def test_cancel_cannot_interleave_with_explicit_discard(self):
        other = self.fixture.manager()
        manager = self.fixture.manager()
        rid = self.create(manager, [])
        manager.wait(rid)
        self.fixture.store.mutate_run(rid, lambda r: r.update(worktree_path=str(self.fixture.root)))

        def discard(*args, **kwargs):
            with self.assertRaisesRegex(ValueError, "正在更新"):
                other.cancel(rid)

        with patch("v6_runner.worktree_runner.discard_worktree", side_effect=discard) as remove:
            result = manager.verdict(rid, "s1", dict(action="reject", discard_worktree=True))
        remove.assert_called_once()
        self.assertTrue(result["worktree_closed"])
        self.assertEqual(result["state"], "rejected")

    def test_handoff_and_one_change_do_not_excuse_missing_second_file(self):
        _, calls, manager, rid, stopped = self.recover_two_outputs(remove_second=True)
        with self.assertRaisesRegex(ValueError, "预期产物不存在"):
            manager.recover(rid, "s1", self.action())
        self.assertEqual(self.fixture.store.get_run(rid), stopped)
        self.assertEqual(calls, [1])

    def test_one_of_two_files_may_change_but_recovered_digest_is_binding(self):
        root, calls, manager, rid, stopped = self.recover_two_outputs()
        submitted = manager.recover(rid, "s1", self.action())
        stage = submitted["stages"][0]
        self.assertEqual(stage["state"], "submitted")
        self.assertEqual(stage["call_id"], stopped["stages"][0]["call_id"])
        self.assertEqual(stage["recovery_log"][-1]["artifacts"],
                         {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                          for name in ("a.txt", "b.txt")})
        self.assertEqual(calls, [1])
        (root / "b.txt").write_bytes(b"edited after recovery")
        with self.assertRaisesRegex(ValueError, "恢复后产物已改变"):
            manager.verdict(rid, "s1", {"action": "accept"})
        self.assertEqual(self.fixture.store.get_run(rid)["stages"][1]["state"], "waiting")
        (root / "b.txt").write_bytes(b"unchanged b")
        manager.verdict(rid, "s1", {"action": "accept"})
        self.assertEqual([s["state"] for s in manager.wait(rid)["stages"]], ["accepted", "submitted"])
        self.assertEqual(calls, [1, 1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
