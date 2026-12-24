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
    def test_reading_roots_during_cleanup_does_not_recreate_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            self.assertEqual(worktree_runner.load_workspace_roots(project)[0]["path"], str(project))
            self.assertFalse((project / ".workbench").exists())
            self.assertIn(project, worktree_runner.workspace_directory_index(project))
            project.rmdir()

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

    def test_damaged_registry_preserves_original_on_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "project"
            folder.mkdir()
            worktree_runner.add_workspace_root(root, folder)
            registry = root / ".workbench" / "roots.json"
            for damaged in (b"[", b"{}", b'[{"path":"relative"}]'):
                registry.write_bytes(damaged)
                for mutate in (worktree_runner.add_workspace_root, worktree_runner.remove_workspace_root):
                    with self.assertRaises(worktree_runner.WorktreeError):
                        mutate(root, folder)
                    self.assertEqual(registry.read_bytes(), damaged)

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
    def test_task_actions_and_calendar_use_the_live_project_contract(self):
        from unittest.mock import patch
        try:
            from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QPlainTextEdit, QPushButton
        except ImportError:
            self.skipTest("PySide6 not yet installed")
        from call_ledger import CallLedger
        from panels_tasks_clean import TasksCleanPanel
        from panels_usage import UsageCalendarPanel
        from project_connector import Exchange

        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sample.py").write_text("value = 1\n", encoding="utf-8")
            tasks = TasksCleanPanel(lambda: str(root))

            def fill(dialog):
                dialog.findChild(QLineEdit).setText("Verify a task")
                for field, value in zip(dialog.findChildren(QPlainTextEdit), ("Check sample", "sample.py", "Value is one"), strict=True):
                    field.setPlainText(value)
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                return dialog.result()

            with patch.object(QDialog, "exec", fill):
                next(b for b in tasks.findChildren(QPushButton) if b.text() == "新建任务").click()
            ex = Exchange(root)
            task_id = tasks.selected_task[1]["id"]
            self.assertEqual(ex.get(task_id)["state"], "queued")
            self.assertFalse(tasks.requeue_btn.isEnabled())
            ex.claim(task_id, "fixture")
            tasks.refresh_all(task_id)
            self.assertTrue(tasks.requeue_btn.isEnabled())
            with patch("panels_tasks_clean.QInputDialog.getText", return_value=("executor stopped", True)):
                tasks.requeue_btn.click()
            self.assertEqual(ex.get(task_id)["state"], "queued")
            self.assertFalse(tasks.requeue_btn.isEnabled())

            ledger = CallLedger(root)
            for day, value, quality in ((1, 42, "actual"), (2, 0, "actual"), (3, None, "unknown")):
                ident = f"fixture-{day}"
                ledger.begin(ident, dict(task_id=task_id, phase="review", attempt=1,
                    agent="fixture", model="fixture-v1", usage_profile="native", version="1", account_alias="local"))
                ledger.finish(ident, "completed", 1, [
                    dict(id=ident + "-tokens", metric="output_tokens", value=value, quality=quality, source="fixture"),
                    dict(id=ident + "-requests", metric="requests", value=3, quality="actual", source="fixture"),
                ])
                with ledger.exchange.connect() as db:
                    db.execute("UPDATE call_records SET recorded_at=? WHERE id=?",
                               (f"2026-12-{day:02d}T02:00:00+00:00", ident))
            calendar = UsageCalendarPanel(lambda: str(root))
            calendar.year, calendar.month = 2026, 12
            calendar.refresh_all()
            self.assertEqual([calendar.grid.itemAt(i).widget().text() for i in range(4)],
                             ["1\n42", "2\n0", "3\n未知", "4\n—"])
            calendar.grid.itemAt(0).widget().click()
            self.assertIn("10:00", calendar.det_list.item(0).text())
            calendar.metric_cb.setCurrentIndex(calendar.metric_cb.findData("requests"))
            self.assertEqual(calendar.grid.itemAt(0).widget().text(), "1\n3")
            self.assertEqual(calendar.selected_date, "2026-12-01")
            tasks.close()
            calendar.close()
            app.processEvents()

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
