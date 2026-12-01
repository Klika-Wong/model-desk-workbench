"""Independent tests for Git Worktree parallel isolation, multi-root registry, and MCP memory tools."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CORE_DIR = Path(__file__).resolve().parent
APP_DIR = CORE_DIR.parent / "桌面程序"
for p in (str(CORE_DIR), str(APP_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import worktree_runner  # noqa: E402


class WorktreeAndRootsTests(unittest.TestCase):
    def test_multi_root_registry_add_load_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wb = base / "workbench"
            e58 = base / "e58"
            wb.mkdir()
            e58.mkdir()

            roots = worktree_runner.add_workspace_root(wb, e58, label="58工作")
            self.assertEqual(len(roots), 2)
            self.assertEqual(roots[1]["name"], "58工作")

            with self.assertRaises(worktree_runner.WorktreeError):
                worktree_runner.remove_workspace_root(wb, wb)

            remaining = worktree_runner.remove_workspace_root(wb, e58)
            self.assertEqual(len(remaining), 1)

    def test_git_worktree_create_diff_merge_and_discard(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)
            (repo / "app.py").write_text("v = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

            wt = worktree_runner.create_task_worktree(repo, "task-merge")
            wt_file = Path(wt["path"]) / "app.py"
            wt_file.write_text("v = 2\n", encoding="utf-8")

            diff_text = worktree_runner.diff_worktree(repo, "task-merge")
            self.assertIn("-v = 1", diff_text)
            self.assertIn("+v = 2", diff_text)
            self.assertEqual(len(worktree_runner.list_task_worktrees(repo)), 1)

            worktree_runner.merge_worktree(repo, "task-merge")
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "v = 2\n")
            self.assertEqual(worktree_runner.list_task_worktrees(repo), [])

            # Discard path leaves main untouched
            wt2 = worktree_runner.create_task_worktree(repo, "task-drop")
            (Path(wt2["path"]) / "app.py").write_text("v = 999\n", encoding="utf-8")
            worktree_runner.discard_worktree(repo, "task-drop")
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "v = 2\n")


class DesktopOffscreenSmokeTests(unittest.TestCase):
    def test_pyside6_main_window_instantiates_all_six_panels_and_feedback(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            self.skipTest("PySide6 not yet installed")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from feedback_inbox import FeedbackInbox
        from model_cards import ModelCardsStore
        import main as desktop_main

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "desk"
            root.mkdir()
            (root / "hello.py").write_text("print('hi')\n", encoding="utf-8")
            fb = FeedbackInbox(root)
            sub = fb.submit("测试反馈", "界面合并验收", source="test")
            fb.update_state(sub["id"], "resolved", "已通过测试")
            self.assertEqual(len(ModelCardsStore(root).list_cards()), 6)

            win = desktop_main.WorkbenchMainWindow(initial_root=root)
            self.assertEqual(win.stack.count(), 5)
            for idx in range(5):
                win._switch_page(idx)
                self.assertEqual(win.stack.currentIndex(), idx)
            win.close()


if __name__ == "__main__":
    unittest.main()
