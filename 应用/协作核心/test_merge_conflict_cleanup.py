import tempfile
import unittest
from pathlib import Path

import worktree_runner as w


class MergeIsolationTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        (self.repo / ".gitignore").write_text(".workbench/\n")
        (self.repo / "data").write_text("base\n")
        (self.repo / "note").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.wt = Path(w.create_task_worktree(self.repo, "review")["path"])
        (self.wt / "data").write_text("worker\n")

    def git(self, *args):
        return w._git(self.repo, *args).stdout.strip()

    def test_conflict_keeps_main_and_task_retryable(self):
        (self.repo / "data").write_text("main\n")
        self.git("commit", "-qam", "main")
        head = self.git("rev-parse", "HEAD")
        (self.repo / "note").write_text("local edit\n")
        before = self.git("status", "--porcelain")
        with self.assertRaises(w.WorktreeError):
            w.merge_task_branch(self.repo, "review")
        self.assertFalse((self.repo / ".git/MERGE_HEAD").exists())
        self.assertEqual(self.git("ls-files", "-u"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.repo / "note").read_text(), "local edit\n")
        self.assertEqual((self.wt / "data").read_text(), "worker\n")
        self.assertEqual(self.git("worktree", "list", "--porcelain").count("worktree "), 2)
        w._git(self.wt, "merge", head, check=False)
        (self.wt / "data").write_text("resolved\n")
        w._git(self.wt, "add", "data")
        w._git(self.wt, "commit", "-qm", "resolve")
        tip = w.merge_task_branch(self.repo, "review")
        self.assertEqual(self.git("rev-parse", "HEAD^2"), tip)
        self.assertEqual((self.repo / "data").read_text(), "resolved\n")
        self.assertEqual((self.repo / "note").read_text(), "local edit\n")

    def test_user_merge_is_preserved(self):
        self.git("branch", "other")
        self.git("checkout", "-q", "other")
        (self.repo / "data").write_text("other\n")
        self.git("commit", "-qam", "other")
        self.git("checkout", "-q", "-")
        (self.repo / "data").write_text("main\n")
        self.git("commit", "-qam", "main")
        w._git(self.repo, "merge", "other", check=False)
        before = self.git("rev-parse", "MERGE_HEAD"), self.git("ls-files", "-u")
        with self.assertRaises(w.WorktreeError):
            w.merge_task_branch(self.repo, "review")
        self.assertEqual(before, (self.git("rev-parse", "MERGE_HEAD"), self.git("ls-files", "-u")))


if __name__ == "__main__":
    unittest.main()
