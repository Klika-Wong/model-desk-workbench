"""Normal lifecycle regressions; no provider, network, or private inputs."""
import hashlib
import threading
import unittest
from unittest.mock import patch

import test_v6_backend as fixtures
from v6_runner import RunManager


class ReviewedBatchEvidence(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.V6BackendTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.store = self.fixture.store
        self.actions = dict(action="submit", expected_attempt=1, notes="核对模拟产物")

    def test_cancel_during_preparation_blocks_old_file_without_dispatch(self):
        from v6_runner import resolve_effective_rules
        entered, resume = threading.Event(), threading.Event()
        calls = []

        def prepare(*args, **kwargs):
            entered.set()
            if not resume.wait(10):
                raise TimeoutError("rule fixture stalled")
            return resolve_effective_rules(*args, **kwargs)

        def execute(*args, **kwargs):
            calls.append(1)
            return fixtures.fake_runner(*args, **kwargs)

        proof = self.fixture.root / "proof.txt"
        proof.write_bytes(b"previous attempt")
        manager = self.fixture.manager(execute)
        with patch("v6_runner.resolve_effective_rules", side_effect=prepare):
            rid = manager.create(dict(stages=[fixtures.stage(expected_artifacts=["proof.txt"])],
                                      isolate_worktree=False))["run_id"]
            try:
                self.assertTrue(entered.wait(10))
                self.assertEqual(self.store.get_run(rid)["stages"][0]["state"], "running")
                manager.cancel(rid)
            finally:
                resume.set()
            stopped = manager.wait(rid)
        self.assertEqual(stopped["stages"][0]["interrupted_from"], "running")
        with self.assertRaisesRegex(ValueError, "派发"):
            manager.recover(rid, "s1", self.actions)
        with self.assertRaises(ValueError):
            manager.verdict(rid, "s1", {"action": "accept"})
        self.assertEqual(self.store.get_run(rid)["state"], "cancelled")
        self.assertEqual(proof.read_bytes(), b"previous attempt")
        self.assertEqual(self.store.ledger.export()["calls"], [])
        self.assertEqual(calls, [])

    def test_restart_during_preparation_does_not_submit_old_artifact(self):
        calls = []

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            calls.append(1)
            (cwd / "proof.txt").write_text("fresh fixture", encoding="utf8")
            return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)

        root = self.fixture.root
        (root / "proof.txt").write_text("prior fixture", encoding="utf8")
        manager = self.fixture.manager(execute)
        run = manager.create(dict(stages=[fixtures.stage(expected_artifacts=["proof.txt"])],
                                  auto_start=False, isolate_worktree=False))
        with patch("v6_runner.resolve_effective_rules", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                manager._execute_stage(run, run["stages"][0], threading.Event())
        self.assertEqual(self.store.get_run(run["run_id"])["stages"][0]["state"], "running")
        restarted = self.fixture.manager(execute)
        with self.assertRaisesRegex(ValueError, "派发"):
            restarted.recover(run["run_id"], "s1", self.actions)
        self.assertEqual(self.store.ledger.export()["calls"], [])
        self.assertEqual(calls, [])
        restarted.recover(run["run_id"], "s1", dict(self.actions, action="retry"))
        state = restarted.wait(run["run_id"])
        self.assertEqual(state["stages"][0]["attempt"], 2)
        self.assertEqual(state["stages"][0]["state"], "submitted")
        self.assertEqual(calls, [1])

    def test_later_reservation_does_not_inherit_previous_dispatch(self):
        calls = []

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                kwargs.get("on_handoff", lambda: None)()
                (cwd / "proof.txt").write_text("first attempt", encoding="utf8")
            return dict(ok=False, result_unknown=True, error="fixture disconnected")

        manager = self.fixture.manager(execute)
        run = manager.create(dict(stages=[fixtures.stage(expected_artifacts=["proof.txt"])],
                                  isolate_worktree=False))
        rid = run["run_id"]
        self.assertEqual(manager.wait(rid)["state"], "pending_recovery")
        manager.recover(rid, "s1", dict(self.actions, action="retry"))
        second = manager.wait(rid)["stages"][0]
        self.assertEqual(second["attempt"], 2)
        with self.assertRaisesRegex(ValueError, "派发"):
            manager.recover(rid, "s1", dict(self.actions, expected_attempt=2))
        self.assertEqual(len(self.store.ledger.export()["calls"]), 2)
        self.assertEqual(calls, [1, 1])

    def test_confirmed_handoff_still_requires_current_changed_artifact(self):
        root = self.fixture.root
        (root / "proof.txt").write_text("unchanged fixture", encoding="utf8")

        def execute(*args, **kwargs):
            kwargs.get("on_handoff", lambda: None)()
            return dict(ok=False, result_unknown=True, error="fixture connection ended")

        manager = self.fixture.manager(execute)
        run = manager.create(dict(stages=[fixtures.stage(expected_artifacts=["proof.txt"])],
                                  isolate_worktree=False))
        rid = run["run_id"]
        self.assertEqual(manager.wait(rid)["state"], "pending_recovery")
        with self.assertRaisesRegex(ValueError, "产物变化"):
            manager.recover(rid, "s1", self.actions)
        self.assertEqual(len(self.store.ledger.export()["calls"]), 1)

    def test_restart_after_handoff_preserves_original_call_without_replay(self):
        calls = []
        receipt_bytes = b"new declared fixture"

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            calls.append(1)
            kwargs.get("on_handoff", lambda: None)()
            (cwd / "proof.txt").write_bytes(receipt_bytes)
            raise SystemExit  # normal fixture for a process that exited before finalisation

        manager = self.fixture.manager(execute)
        run = manager.create(dict(stages=[fixtures.stage(expected_artifacts=["proof.txt"])],
                                  auto_start=False, isolate_worktree=False))
        rid = run["run_id"]
        with self.assertRaises(SystemExit):
            manager._execute_stage(run, run["stages"][0], threading.Event())
        restarted = self.fixture.manager(execute)
        existing, = self.store.ledger.export()["calls"]
        outcome = restarted.recover(rid, "s1", self.actions)
        self.assertEqual(outcome["state"], "submitted")
        self.assertEqual(outcome["stages"][0]["call_id"], existing["id"])
        self.assertEqual(outcome["stages"][0]["recovery_log"][-1]["artifacts"]["proof.txt"],
                         hashlib.sha256(receipt_bytes).hexdigest())
        restarted.cancel(rid)
        reopened = restarted.recover(rid, "s1", self.actions)
        self.assertEqual(reopened["state"], "submitted")
        self.assertEqual(restarted.verdict(rid, "s1", {"action":"accept"})["state"], "accepted")
        self.assertEqual(self.store.ledger.export()["calls"], [existing])
        self.assertEqual(calls, [1])

    def test_closed_worktree_returns_only_requested_file_diff_for_both_formats(self):
        self.fixture.init_git()

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            (cwd / "a.txt").write_text("first ordinary change\n", encoding="utf8")
            (cwd / "b.txt").write_text("second ordinary change\n", encoding="utf8")
            return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)

        manager = self.fixture.manager(execute)
        rid = manager.create(dict(stages=[fixtures.stage()], isolate_worktree=True))["run_id"]
        manager.wait(rid)
        closed = manager.verdict(rid, "s1", dict(action="reject", discard_worktree=True))
        self.assertTrue(closed["worktree_closed"])
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    self.store.mutate_run(rid, lambda r: r["evidence"].pop("patch_ranges", None))
                self.assertIn("second ordinary change", manager.diff(rid)["diff"])
                a = manager.diff(rid, "a.txt")
                b = manager.diff(rid, "b.txt")
                self.assertIn("first ordinary change", a["diff"])
                self.assertNotIn("second ordinary change", a["diff"])
                self.assertIn("second ordinary change", b["diff"])
                self.assertNotIn("first ordinary change", b["diff"])
                self.assertEqual(a["content"], "")
                self.assertEqual(manager.diff(rid, "not-listed.txt")["diff"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
