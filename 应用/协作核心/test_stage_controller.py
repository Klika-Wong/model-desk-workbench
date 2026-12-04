"""Isolated unit tests for StageController covering all 5 stage-continuation invariants."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_controller import StageController, StageWorkflowError


class TestStageController(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ctrl = StageController(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _create_two_stage_goal(self, goal_id="goal-1"):
        return self.ctrl.create_goal(
            goal_id,
            "Two-stage continuation test",
            [
                {
                    "stage_id": "s1",
                    "title": "Stage 1: Produce spec",
                    "depends_on": None,
                    "executor": "opencode",
                    "model": "opencode-go/deepseek-v4.1-flash",
                    "effort": "medium",
                    "prompt": "Write stage1_out.txt",
                    "expected_artifacts": ["stage1_out.txt"],
                },
                {
                    "stage_id": "s2",
                    "title": "Stage 2: Review & extend",
                    "depends_on": "s1",
                    "executor": "workbuddy",
                    "model": "deepseek-v4-pro",
                    "effort": "high",
                    "prompt": "Read stage1_out.txt and write stage2_out.txt",
                    "expected_artifacts": ["stage2_out.txt"],
                },
            ],
        )

    def test_upstream_acceptance_gate(self):
        self._create_two_stage_goal()
        # Downstream s2 must be blocked while s1 is ready/in_flight/submitted
        with self.assertRaises(StageWorkflowError):
            self.ctrl.acquire_dispatch("goal-1", "s2", "req-s2-early")

        claim = self.ctrl.acquire_dispatch("goal-1", "s1", "req-s1")
        self.assertTrue(claim["acquired"])
        (self.root / "stage1_out.txt").write_text("v1", encoding="utf-8")
        self.ctrl.complete_dispatch("goal-1", "s1", claim["dispatch_id"], ok=True, output="done")

        # Still blocked after submitted (not yet controller-accepted)
        with self.assertRaises(StageWorkflowError):
            self.ctrl.acquire_dispatch("goal-1", "s2", "req-s2-before-accept")

        # After accept_stage, s2 unlocks to ready
        acc = self.ctrl.accept_stage("goal-1", "s1", "brain", ["stage1_out.txt"], "verified")
        self.assertEqual(acc["state"], "accepted")
        goal = self.ctrl.get_goal("goal-1")
        self.assertEqual(goal["stages"][1]["state"], "ready")

    def test_stale_handoff_keeps_downstream_waiting(self):
        self._create_two_stage_goal()
        claim = self.ctrl.acquire_dispatch("goal-1", "s1", "req-s1")
        art = self.root / "stage1_out.txt"
        art.write_text("original content", encoding="utf-8")
        self.ctrl.complete_dispatch("goal-1", "s1", claim["dispatch_id"], ok=True)
        self.ctrl.accept_stage("goal-1", "s1", "brain", ["stage1_out.txt"])

        # Modify artifact after acceptance -> handoff becomes stale
        art.write_text("tampered content", encoding="utf-8")
        with self.assertRaises(StageWorkflowError) as ctx:
            self.ctrl.acquire_dispatch("goal-1", "s2", "req-s2-stale")
        self.assertIn("stale", str(ctx.exception).lower())
        # Must persist waiting state and clear active_dispatch_id!
        goal = self.ctrl.get_goal("goal-1")
        self.assertEqual(goal["stages"][1]["state"], "waiting")
        self.assertIsNone(goal["stages"][1]["active_dispatch_id"])
        # Re-verify still fails while tampered
        with self.assertRaises(StageWorkflowError):
            self.ctrl.reverify_and_unlock("goal-1", "s2")
        # Restore artifact -> explicit reverify_and_unlock transitions waiting -> ready
        art.write_text("original content", encoding="utf-8")
        unlocked = self.ctrl.reverify_and_unlock("goal-1", "s2")
        self.assertEqual(unlocked["state"], "ready")

    def test_returned_submission_keeps_output_and_requires_a_fresh_request(self):
        self._create_two_stage_goal()
        claim = self.ctrl.acquire_dispatch("goal-1", "s1", "original")
        dispatch = claim["dispatch_id"]
        (self.root / "stage1_out.txt").write_text("first attempt", encoding="utf-8")
        with self.assertRaises(StageWorkflowError):
            self.ctrl.accept_stage("goal-1", "s1", "reviewer", ["stage1_out.txt"])
        self.ctrl.complete_dispatch("goal-1", "s1", dispatch, True, "original output", usage={"output": 4})
        with self.assertRaises(StageWorkflowError):
            self.ctrl.reject_stage("goal-1", "s1", "stale", "reviewer", "needs correction")
        returned = self.ctrl.reject_stage("goal-1", "s1", dispatch, "reviewer", "needs correction")
        self.assertEqual(returned["state"], "failed")
        self.assertEqual(returned["notes"], "needs correction")
        self.assertEqual(self.ctrl.get_goal("goal-1")["stages"][1]["state"], "waiting")
        self.assertFalse(self.ctrl.acquire_dispatch("goal-1", "s1", "original")["acquired"])
        retry = self.ctrl.acquire_dispatch("goal-1", "s1", "corrected")
        self.assertTrue(retry["acquired"])
        with self.assertRaises(StageWorkflowError):
            self.ctrl.complete_dispatch("goal-1", "s1", dispatch, True, "late overwrite")
        self.assertEqual(self.ctrl.get_goal("goal-1")["stages"][0]["state"], "in_flight")
        history = {row["dispatch_id"]: row for row in self.ctrl.get_goal("goal-1")["dispatches"]}
        self.assertEqual(history[dispatch]["status"], "rejected")
        self.assertEqual(history[dispatch]["output"], "original output")
        self.assertEqual(history[dispatch]["usage"], {"output": 4})

    def test_request_id_idempotency_blocks_replay(self):
        self._create_two_stage_goal()
        c1 = self.ctrl.acquire_dispatch("goal-1", "s1", "req-idem-1")
        self.assertTrue(c1["acquired"])
        self.ctrl.complete_dispatch("goal-1", "s1", c1["dispatch_id"], ok=False, error="transient")
        # Replaying the exact same request_id must be rejected even after failed
        c2 = self.ctrl.acquire_dispatch("goal-1", "s1", "req-idem-1")
        self.assertFalse(c2["acquired"])
        self.assertEqual(c2["reason"], "duplicate_request_id")
        self.assertEqual(c2["active_dispatch_id"], c1["dispatch_id"])

    def test_cross_project_and_cross_goal_handoff_rejected(self):
        self._create_two_stage_goal("goal-a")
        art = self.root / "stage1_out.txt"
        art.write_text("ok", encoding="utf-8")
        handoff = self.ctrl.compute_handoff("goal-a", "s1", ["stage1_out.txt"])

        ok, reason = self.ctrl.verify_handoff(handoff, "goal-b", "s1")
        self.assertFalse(ok)
        self.assertIn("mismatch", reason)

        with tempfile.TemporaryDirectory() as other_dir:
            other_ctrl = StageController(other_dir)
            ok2, reason2 = other_ctrl.verify_handoff(handoff, "goal-a", "s1")
            self.assertFalse(ok2)
            self.assertIn("project mismatch", reason2)

    def test_concurrent_duplicate_dispatch_single_winner(self):
        self._create_two_stage_goal()
        barrier = threading.Barrier(4)
        results = []
        lock = threading.Lock()

        def worker(i: int):
            barrier.wait()
            res = self.ctrl.acquire_dispatch("goal-1", "s1", f"req-concurrent-{i}")
            with lock:
                results.append(res)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        winners = [r for r in results if r["acquired"]]
        losers = [r for r in results if not r["acquired"]]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(losers), 3)
        winner_id = winners[0]["dispatch_id"]
        for loser in losers:
            self.assertEqual(loser["active_dispatch_id"], winner_id)

    def test_cancelled_stage_is_irreversible_terminal_state(self):
        self._create_two_stage_goal()
        self.ctrl.cancel_stage("goal-1", "s1", "user cancelled")
        self.ctrl.cancel_stage("goal-1", "s2", "user cancelled downstream")

        # Cannot dispatch, accept, recover, or requeue
        with self.assertRaises(StageWorkflowError):
            self.ctrl.acquire_dispatch("goal-1", "s1", "req-after-cancel")
        with self.assertRaises(StageWorkflowError):
            self.ctrl.requeue_from_recovery("goal-1", "s1", "try revive")
        recovered = self.ctrl.recover_after_restart("goal-1")
        self.assertEqual(recovered, [])
        goal = self.ctrl.get_goal("goal-1")
        self.assertEqual(goal["stages"][0]["state"], "cancelled")
        self.assertEqual(goal["stages"][1]["state"], "cancelled")

    def test_restart_recovery_prevents_silent_redispatch(self):
        self._create_two_stage_goal()
        claim = self.ctrl.acquire_dispatch("goal-1", "s1", "req-before-crash")
        self.assertTrue(claim["acquired"])

        # Simulate process restart while s1 is in_flight
        recovered = self.ctrl.recover_after_restart("goal-1")
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["state"], "pending_recovery")

        # Silent dispatch MUST fail
        with self.assertRaises(StageWorkflowError) as ctx:
            self.ctrl.acquire_dispatch("goal-1", "s1", "req-silent-retry")
        self.assertIn("pending_recovery", str(ctx.exception))

        # Explicit operator requeue moves to ready
        requeued = self.ctrl.requeue_from_recovery("goal-1", "s1", "verified previous run died cleanly")
        self.assertEqual(requeued["state"], "ready")
        claim2 = self.ctrl.acquire_dispatch("goal-1", "s1", "req-after-requeue")
        self.assertTrue(claim2["acquired"])

    def test_end_to_end_two_stage_auto_continue(self):
        self._create_two_stage_goal()
        seen_handoffs = []

        def runner_factory(stage):
            def _run(st, handoff):
                seen_handoffs.append((st["stage_id"], st["executor"], handoff))
                if st["stage_id"] == "s1":
                    (self.root / "stage1_out.txt").write_text("stage1-evidence", encoding="utf-8")
                    return {"ok": True, "output": "s1 ok", "usage": {"input_tokens": 100, "output_tokens": 20}}
                assert handoff is not None and handoff["stage_id"] == "s1"
                prev = (self.root / "stage1_out.txt").read_text(encoding="utf-8")
                (self.root / "stage2_out.txt").write_text(f"reviewed:{prev}", encoding="utf-8")
                return {"ok": True, "output": "s2 ok", "usage": {"input_tokens": 150, "output_tokens": 30}}
            return _run

        def accept_fn(stage, run_res):
            return True, stage["expected_artifacts"], f"accepted {stage['stage_id']}"

        outcome = self.ctrl.auto_continue("goal-1", runner_factory, accept_fn)
        self.assertEqual(outcome["goal"]["status"], "completed")
        self.assertEqual(len(outcome["steps"]), 2)
        self.assertEqual(seen_handoffs[0][1], "opencode")
        self.assertEqual(seen_handoffs[1][1], "workbuddy")
        self.assertIsNotNone(seen_handoffs[1][2]["handoff_sha256"])
        self.assertEqual((self.root / "stage2_out.txt").read_text(encoding="utf-8"), "reviewed:stage1-evidence")


if __name__ == "__main__":
    unittest.main()
