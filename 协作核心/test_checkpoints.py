"""Tests for checkpoints.py -- offline, temp-directory, no network.

Coverage targets:
  1. Full lifecycle: planned -> running -> review -> accepted
  2. Forge-completion rejection (cannot skip review)
  3. Artifact SHA-256 change detection
  4. Cross-project handoff rejection
  5. Revision conflict (optimistic lock)
  6. Cancelled is terminal (no revival)
  7. Independent reviewer enforcement
  8. Pause and handoff flow
  9. .model-desk directory rejection
 10. Blocked state round-trip
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest

from checkpoints import CheckpointError, CheckpointStore, STATES


def _identity(project="proj-a", goal="goal-1", stage="s1", task="t1"):
    return {"project": project, "goal": goal, "stage": stage, "task": task}


def _write_artifact(directory, name="output.txt", content=b"hello world"):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(content)
    return path


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class TestCreateAndLoad(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "checkpoints"))

    def test_create_planned(self):
        rec = self.store.create(_identity())
        self.assertEqual(rec["state"], "planned")
        self.assertEqual(rec["revision"], 0)
        self.assertEqual(rec["identity"]["project"], "proj-a")
        # Reload from disk
        loaded = self.store.load(rec["task_id"])
        self.assertEqual(loaded["state"], "planned")
        self.assertEqual(loaded["revision"], 0)

    def test_create_missing_identity_key(self):
        with self.assertRaises(CheckpointError):
            self.store.create({"project": "p", "goal": "g"})

    def test_create_empty_string(self):
        with self.assertRaises(CheckpointError):
            self.store.create({"project": "", "goal": "g", "stage": "s", "task": "t"})

    def test_create_with_artifacts(self):
        art = _write_artifact(self.tmp, "doc.txt", b"test content")
        rec = self.store.create(_identity(), artifacts={"doc": art})
        self.assertIn("doc", rec["artifacts"])
        self.assertEqual(rec["artifacts"]["doc"]["sha256"], _sha256(art))

    def test_list_tasks_filter(self):
        self.store.create(_identity(project="A", goal="g1"))
        self.store.create(_identity(project="B", goal="g2"))
        self.store.create(_identity(project="A", goal="g2"))
        self.assertEqual(len(self.store.list_tasks(project="A")), 2)
        self.assertEqual(len(self.store.list_tasks(project="B")), 1)
        self.assertEqual(len(self.store.list_tasks(goal="g2")), 2)
        self.assertEqual(len(self.store.list_tasks()), 3)


class TestFullLifecycle(unittest.TestCase):
    """planned -> running -> review -> accepted."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity())
        self.tid = self.rec["task_id"]

    def test_happy_path(self):
        r1 = self.store.transition(self.tid, "running", actor="executor")
        self.assertEqual(r1["state"], "running")
        self.assertEqual(r1["revision"], 1)

        r2 = self.store.transition(self.tid, "review", actor="executor")
        self.assertEqual(r2["state"], "review")
        self.assertEqual(r2["revision"], 2)

        r3 = self.store.accept(
            self.tid, reviewer="reviewer",
            evidence_per_item=[
                {"item": "output", "verdict": "pass", "evidence": "checked sha"},
            ],
        )
        self.assertEqual(r3["state"], "accepted")
        self.assertEqual(r3["revision"], 3)

    def test_cannot_skip_review(self):
        """Execution completion must go through review; direct accepted is forbidden."""
        self.store.transition(self.tid, "running", actor="exec")
        with self.assertRaises(CheckpointError) as ctx:
            self.store.transition(self.tid, "accepted", actor="exec")
        self.assertIn("independent review", str(ctx.exception))

    def test_running_cannot_go_planned(self):
        self.store.transition(self.tid, "running", actor="a")
        with self.assertRaises(CheckpointError):
            self.store.transition(self.tid, "planned", actor="a")


class TestForgeCompletion(unittest.TestCase):
    """Cannot forge acceptance without genuine review evidence."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity())
        self.tid = self.rec["task_id"]
        self.store.transition(self.tid, "running", actor="exec")
        self.store.transition(self.tid, "review", actor="exec")

    def test_accept_requires_review_state(self):
        """Accept a task not in review raises error."""
        rec2 = self.store.create(_identity(task="t2"))
        with self.assertRaises(CheckpointError) as ctx:
            self.store.accept(
                rec2["task_id"], reviewer="rev",
                evidence_per_item=[{"item": "x", "verdict": "pass", "evidence": "ok"}],
            )
        self.assertIn("review", str(ctx.exception))

    def test_accept_with_failing_verdict(self):
        with self.assertRaises(CheckpointError) as ctx:
            self.store.accept(
                self.tid, reviewer="reviewer",
                evidence_per_item=[
                    {"item": "a", "verdict": "pass", "evidence": "ok"},
                    {"item": "b", "verdict": "fail", "evidence": "broken"},
                ],
            )
        self.assertIn("pass", str(ctx.exception))

    def test_self_review_rejected(self):
        """The executor who submitted for review cannot accept."""
        with self.assertRaises(CheckpointError) as ctx:
            self.store.accept(
                self.tid, reviewer="exec",
                evidence_per_item=[{"item": "x", "verdict": "pass", "evidence": "ok"}],
            )
        self.assertIn("differ", str(ctx.exception))

    def test_empty_evidence(self):
        with self.assertRaises(CheckpointError):
            self.store.accept(self.tid, reviewer="rev", evidence_per_item=[])


class TestArtifactHashChange(unittest.TestCase):
    """Artifact SHA-256 mismatch is detected during handoff."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.art = _write_artifact(self.tmp, "result.txt", b"original")
        self.rec = self.store.create(
            _identity(), artifacts={"result": self.art},
        )
        self.tid = self.rec["task_id"]
        self.store.transition(self.tid, "running", actor="exec")
        self.store.pause(
            self.tid, actor="exec",
            completed=["step-1"], uncompleted=["step-2"],
            reason="switching shift", next_steps=["finish step-2"],
            artifacts={"result": self.art},
        )

    def test_hash_match_ok(self):
        rec = self.store.handoff(
            self.tid, new_actor="exec-b", confirm_read=True,
            expected_project="proj-a", expected_goal="goal-1",
            artifact_paths={"result": self.art},
        )
        self.assertIn("handoff", [h.get("event") for h in rec["history"]])

    def test_hash_mismatch_rejected(self):
        # Tamper with the artifact
        with open(self.art, "wb") as fh:
            fh.write(b"TAMPERED")
        with self.assertRaises(CheckpointError) as ctx:
            self.store.handoff(
                self.tid, new_actor="exec-b", confirm_read=True,
                expected_project="proj-a", expected_goal="goal-1",
                artifact_paths={"result": self.art},
            )
        self.assertIn("mismatch", str(ctx.exception))

    def test_verify_artifacts_api(self):
        result = self.store.verify_artifacts(
            self.tid, paths={"result": self.art},
        )
        self.assertTrue(result["ok"])
        # Now tamper
        with open(self.art, "wb") as fh:
            fh.write(b"CHANGED")
        result = self.store.verify_artifacts(
            self.tid, paths={"result": self.art},
        )
        self.assertFalse(result["ok"])
        self.assertEqual(len(result["mismatches"]), 1)


class TestCrossProject(unittest.TestCase):
    """Handoff rejects mismatched project/goal."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity(project="alpha", goal="g1"))
        self.tid = self.rec["task_id"]
        self.store.transition(self.tid, "running", actor="exec")
        self.store.pause(
            self.tid, actor="exec",
            completed=["done-1"], uncompleted=["todo-1"],
            reason="break", next_steps=["resume"],
        )

    def test_project_mismatch(self):
        with self.assertRaises(CheckpointError) as ctx:
            self.store.handoff(
                self.tid, new_actor="new",
                confirm_read=True, expected_project="beta", expected_goal="g1",
            )
        self.assertIn("project mismatch", str(ctx.exception))

    def test_goal_mismatch(self):
        with self.assertRaises(CheckpointError) as ctx:
            self.store.handoff(
                self.tid, new_actor="new",
                confirm_read=True, expected_project="alpha", expected_goal="g999",
            )
        self.assertIn("goal mismatch", str(ctx.exception))

    def test_matching_identity_ok(self):
        rec = self.store.handoff(
            self.tid, new_actor="new", confirm_read=True,
            expected_project="alpha", expected_goal="g1",
        )
        self.assertEqual(rec["actor"], "new")


class TestRevisionConflict(unittest.TestCase):
    """Optimistic lock prevents silent overwrites."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity())
        self.tid = self.rec["task_id"]

    def test_conflict_on_stale_revision(self):
        """Simulate two concurrent writers: one wins, the other sees a conflict.

        We monkey-patch _atomic_write so that between the load (which reads
        revision N) and the os.replace (which needs N to still be on disk),
        a second writer bumps the file to N+1.
        """
        self.store.transition(self.tid, "running", actor="a")
        # Now on-disk revision is 1.

        import checkpoints as mod
        original_atomic = mod._atomic_write
        injected = {"done": False}

        def racing_atomic(path, data, expected_revision):
            # First call from transition: before the real write, bump the
            # on-disk revision to simulate a concurrent writer.
            if not injected["done"]:
                injected["done"] = True
                # Concurrent writer bumps revision from 1 to 99
                with open(path, "r", encoding="utf-8") as fh:
                    disk = json.load(fh)
                disk["revision"] = 99
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(disk, fh)
            return original_atomic(path, data, expected_revision)

        mod._atomic_write = racing_atomic
        try:
            with self.assertRaises(CheckpointError) as ctx:
                self.store.transition(self.tid, "review", actor="a")
            self.assertIn("version conflict", str(ctx.exception))
        finally:
            mod._atomic_write = original_atomic


class TestCancelledTerminal(unittest.TestCase):
    """Cancelled tasks cannot be revived."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity())
        self.tid = self.rec["task_id"]

    def test_cancel_from_planned(self):
        rec = self.store.cancel(self.tid, actor="mgr", reason="no longer needed")
        self.assertEqual(rec["state"], "cancelled")

    def test_cannot_transition_after_cancel(self):
        self.store.cancel(self.tid, actor="mgr", reason="done")
        with self.assertRaises(CheckpointError) as ctx:
            self.store.transition(self.tid, "running", actor="a")
        self.assertIn("terminal", str(ctx.exception))

    def test_cannot_cancel_twice(self):
        self.store.cancel(self.tid, actor="mgr", reason="x")
        with self.assertRaises(CheckpointError):
            self.store.cancel(self.tid, actor="mgr", reason="y")

    def test_cannot_cancel_accepted(self):
        self.store.transition(self.tid, "running", actor="exec")
        self.store.transition(self.tid, "review", actor="exec")
        self.store.accept(
            self.tid, reviewer="rev",
            evidence_per_item=[{"item": "x", "verdict": "pass", "evidence": "ok"}],
        )
        with self.assertRaises(CheckpointError):
            self.store.cancel(self.tid, actor="mgr", reason="too late")

    def test_cannot_pause_cancelled(self):
        self.store.cancel(self.tid, actor="mgr", reason="x")
        with self.assertRaises(CheckpointError):
            self.store.pause(
                self.tid, actor="a",
                completed=["x"], uncompleted=["y"],
                reason="r", next_steps=["n"],
            )


class TestBlockedRoundTrip(unittest.TestCase):
    """running -> blocked -> running round-trip."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity())
        self.tid = self.rec["task_id"]
        self.store.transition(self.tid, "running", actor="a")

    def test_block_and_unblock(self):
        r1 = self.store.transition(
            self.tid, "blocked", actor="a", reason="waiting for data",
        )
        self.assertEqual(r1["state"], "blocked")
        r2 = self.store.transition(self.tid, "running", actor="a")
        self.assertEqual(r2["state"], "running")

    def test_blocked_requires_reason(self):
        with self.assertRaises(CheckpointError) as ctx:
            self.store.transition(self.tid, "blocked", actor="a")
        self.assertIn("reason", str(ctx.exception))

    def test_cancel_from_blocked(self):
        self.store.transition(self.tid, "blocked", actor="a", reason="stuck")
        rec = self.store.cancel(self.tid, actor="mgr", reason="abandon")
        self.assertEqual(rec["state"], "cancelled")


class TestPauseAndHandoff(unittest.TestCase):
    """Pause records progress; handoff verifies and transfers."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))
        self.rec = self.store.create(_identity())
        self.tid = self.rec["task_id"]
        self.store.transition(self.tid, "running", actor="exec-a")

    def test_pause_records_progress(self):
        rec = self.store.pause(
            self.tid, actor="exec-a",
            completed=["item-1", "item-2"],
            uncompleted=["item-3"],
            reason="end of shift",
            next_steps=["finish item-3", "run tests"],
        )
        pr = rec["pause_record"]
        self.assertEqual(pr["completed"], ["item-1", "item-2"])
        self.assertEqual(pr["reason"], "end of shift")

    def test_handoff_requires_paused_or_accepted(self):
        # Task is running but not paused
        with self.assertRaises(CheckpointError) as ctx:
            self.store.handoff(
                self.tid, new_actor="exec-b", confirm_read=True,
                expected_project="proj-a", expected_goal="goal-1",
            )
        self.assertIn("paused or accepted", str(ctx.exception))

    def test_handoff_requires_confirm_read(self):
        self.store.pause(
            self.tid, actor="exec-a",
            completed=["x"], uncompleted=["y"],
            reason="r", next_steps=["n"],
        )
        with self.assertRaises(CheckpointError) as ctx:
            self.store.handoff(
                self.tid, new_actor="exec-b", confirm_read=False,
                expected_project="proj-a", expected_goal="goal-1",
            )
        self.assertIn("confirm", str(ctx.exception))

    def test_handoff_accepted_task(self):
        self.store.transition(self.tid, "review", actor="exec-a")
        self.store.accept(
            self.tid, reviewer="rev",
            evidence_per_item=[{"item": "x", "verdict": "pass", "evidence": "ok"}],
        )
        rec = self.store.handoff(
            self.tid, new_actor="next-stage", confirm_read=True,
            expected_project="proj-a", expected_goal="goal-1",
        )
        self.assertEqual(rec["actor"], "next-stage")


class TestModelDeskForbidden(unittest.TestCase):
    """.model-desk directory is never used for storage."""

    def test_reject_model_desk_path(self):
        with self.assertRaises(CheckpointError) as ctx:
            CheckpointStore(os.path.join(tempfile.mkdtemp(), ".model-desk", "ckpt"))
        self.assertIn(".model-desk", str(ctx.exception))

    def test_reject_model_desk_in_middle(self):
        with self.assertRaises(CheckpointError):
            CheckpointStore(os.path.join(tempfile.mkdtemp(), "a", ".model-desk", "b"))


class TestEdgeCases(unittest.TestCase):
    """Miscellaneous edge-case coverage."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = CheckpointStore(os.path.join(self.tmp, "ckpt"))

    def test_load_nonexistent(self):
        with self.assertRaises(CheckpointError):
            self.store.load("does_not_exist")

    def test_unknown_state(self):
        rec = self.store.create(_identity())
        with self.assertRaises(CheckpointError):
            self.store.transition(rec["task_id"], "fantasy", actor="a")

    def test_cancel_via_transition_forbidden(self):
        rec = self.store.create(_identity())
        with self.assertRaises(CheckpointError) as ctx:
            self.store.transition(rec["task_id"], "cancelled", actor="a")
        self.assertIn("cancel", str(ctx.exception).lower())

    def test_states_constant(self):
        expected = {"planned", "running", "review", "accepted", "blocked", "cancelled"}
        self.assertEqual(STATES, expected)


if __name__ == "__main__":
    unittest.main()
