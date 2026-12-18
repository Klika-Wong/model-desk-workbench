"""Targeted cleanup in real temporary Git repositories."""
from pathlib import Path
import tempfile
import unittest

import worktree_runner as w


class StaleWorktreeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wb-stale-")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo with space"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "--allow-empty", "-qm", "base")
        self.paths = {task: Path(w.create_task_worktree(self.repo, task)["path"]) for task in ("A", "B")}

    def git(self, *args):
        return w._git(self.repo, *args).stdout.strip()

    def move(self, task):
        src = self.paths[task]
        dest = self.repo.parent / ("moved " + task)
        self.assertTrue(src.resolve().is_relative_to(self.repo))
        self.assertEqual(dest.resolve().parent, self.repo.parent)
        (src / "draft.txt").write_bytes(task.encode())
        src.rename(dest)
        return dest

    def test_remove_one_of_two_stale_checkouts_then_retry(self):
        moved = {task: self.move(task) for task in ("A", "B")}
        originals = {task: (p / ".git").read_bytes() for task, p in moved.items()}
        records = self.git("worktree", "list", "--porcelain", "-z").split("\0\0")
        self.assertEqual(sum("prunable " in row for row in records), 2)
        b_record, = [row for row in records if "branch refs/heads/wb-task/B\0" in row]
        b_tip = self.git("rev-parse", "wb-task/B")
        for _ in range(2):
            w.discard_worktree(self.repo, "A")
            after = self.git("worktree", "list", "--porcelain", "-z").split("\0\0")
            self.assertIn(b_record, after)
            self.assertEqual(len([row for row in after if row]), 2)
            self.assertFalse(self.git("branch", "--list", "wb-task/A"))
            self.assertEqual(self.git("rev-parse", "wb-task/B"), b_tip)
            for task, path in moved.items():
                self.assertEqual((path / "draft.txt").read_bytes(), task.encode())
                self.assertEqual((path / ".git").read_bytes(), originals[task])
        moved["B"].rename(self.paths["B"])
        self.assertEqual(w._git(self.paths["B"], "branch", "--show-current").stdout.strip(), "wb-task/B")
        self.assertIn("draft.txt", w._git(self.paths["B"], "status", "--porcelain").stdout)

    def test_stale_locked_registration_stays_intact(self):
        self.git("worktree", "lock", "--reason", "offline drive", str(self.paths["A"]))
        self.move("A")
        before = self.git("worktree", "list", "--porcelain", "-z")
        with self.assertRaises(w.WorktreeError):
            w.discard_worktree(self.repo, "A")
        self.assertEqual(self.git("worktree", "list", "--porcelain", "-z"), before)
        self.assertTrue(self.git("branch", "--list", "wb-task/A"))

    def test_stale_path_checked_out_on_another_branch_is_preserved(self):
        w._git(self.paths["A"], "switch", "-c", "different")
        self.move("A")
        before = self.git("worktree", "list", "--porcelain", "-z")
        with self.assertRaises(w.WorktreeError):
            w.discard_worktree(self.repo, "A")
        self.assertEqual(self.git("worktree", "list", "--porcelain", "-z"), before)
        self.assertTrue(self.git("branch", "--list", "wb-task/A"))

    def test_repaired_checkout_at_new_location_is_preserved(self):
        dest = self.move("A")
        self.git("worktree", "repair", str(dest))
        before = self.git("worktree", "list", "--porcelain", "-z")
        with self.assertRaises(w.WorktreeError):
            w.discard_worktree(self.repo, "A")
        self.assertEqual(self.git("worktree", "list", "--porcelain", "-z"), before)
        self.assertEqual((dest / "draft.txt").read_bytes(), b"A")

    def test_reoccupied_original_path_is_preserved(self):
        dest = self.move("A")
        self.paths["A"].mkdir()
        replacement = self.paths["A"] / "unrelated.txt"
        replacement.write_bytes(b"unrelated")
        before = self.git("worktree", "list", "--porcelain", "-z")
        with self.assertRaises(w.WorktreeError):
            w.discard_worktree(self.repo, "A")
        self.assertEqual(self.git("worktree", "list", "--porcelain", "-z"), before)
        self.assertEqual(replacement.read_bytes(), b"unrelated")
        self.assertEqual((dest / "draft.txt").read_bytes(), b"A")

    def test_stale_registration_with_new_commit_survives_receipt_cleanup(self):
        accepted_tip = self.git("rev-parse", "wb-task/A")
        w._git(self.paths["A"], "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
               "commit", "--allow-empty", "-qm", "later work")
        new_tip = self.git("rev-parse", "wb-task/A")
        self.assertNotEqual(new_tip, accepted_tip)
        self.move("A")
        before = self.git("worktree", "list", "--porcelain", "-z")
        with self.assertRaisesRegex(w.WorktreeError, "已变更"):
            w.discard_worktree(self.repo, "A", merged=True, expected_commit=accepted_tip)
        self.assertEqual(self.git("worktree", "list", "--porcelain", "-z"), before)
        self.assertEqual(self.git("rev-parse", "wb-task/A"), new_tip)
