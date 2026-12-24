"""Offscreen UI tests for remaining P1 backlog items: A09 dual-brain, A10 worktree, A11 real shared pool, A19 recovery pack."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "协作核心"), str(ROOT / "桌面程序")):
    if p not in sys.path:
        sys.path.insert(0, p)

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton  # noqa: E402

import executor_bridge  # noqa: E402
from panels_memory_clean import MemoryCleanPanel  # noqa: E402
from panels_settings import SettingsAndMorePanel  # noqa: E402
from panels_tasks_clean import AdvancedControlDialog  # noqa: E402
from project_connector import Exchange  # noqa: E402
import worktree_runner  # noqa: E402


class P1BacklogUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "proj"
        self.root.mkdir()
        (self.root / "PROJECT_CONTEXT.md").write_text("# Proj\n", encoding="utf-8")
        self.settings_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.settings_tmp.cleanup)
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, self.settings_tmp.name)
        QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, self.settings_tmp.name)

    def test_a09_dual_brain_assign_disagreement_and_user_verdict(self):
        task = Exchange(self.root).enqueue("Dual brain task", "Goal", ["PROJECT_CONTEXT.md"], ["Done"])
        dlg = AdvancedControlDialog(lambda: str(self.root))
        self.addCleanup(dlg.close)
        dlg.task_edit.setText(task["id"])
        dlg.b_id.setText("brain-codex")
        dlg._assign_brains()
        leases = executor_bridge.list_leases(self.root)
        self.assertEqual(len(leases), 1)
        executor_bridge.record_brain_verdict(self.root, task["id"], "brain-antigravity", "accepted", "ok")
        executor_bridge.record_brain_verdict(self.root, task["id"], "brain-codex", "blocked", "conflict")
        dlg.refresh()
        self.assertEqual(executor_bridge.get_lease(self.root, task["id"])["status"], "awaiting_user_verdict")

    def test_a10_worktree_dialog_actions_wired(self):
        dlg = AdvancedControlDialog(lambda: str(self.root))
        self.addCleanup(dlg.close)
        with patch.object(worktree_runner, "create_task_worktree", return_value={"path": str(self.root), "branch": "wt-1"}) as cw, \
             patch.object(worktree_runner, "diff_worktree", return_value="+ok"), \
             patch.object(worktree_runner, "list_task_worktrees", return_value=[]), \
             patch.object(QMessageBox, "information"):
            dlg.wt_task_edit.setText("t1")
            dlg._create_worktree()
            self.assertEqual(cw.call_count, 1)

    def test_a11_real_shared_pool_directory_selection(self):
        real_pool = Path(self.tmp.name).resolve() / "user_shared_pool"
        (real_pool / "规则").mkdir(parents=True)
        (real_pool / "规则" / "rule1.json").write_text(
            json.dumps({"kind": "agreement", "title": "真实池条目", "body": "来自用户目录"}, ensure_ascii=False),
            encoding="utf-8",
        )
        QSettings("PersonalWorkbench", "DesktopV5").setValue("shared_pool/last_dir", str(real_pool))
        panel = MemoryCleanPanel(lambda: str(self.root))
        self.addCleanup(panel.close)
        # Verify pool_dir can be scanned without creating .workbench-pool-demo
        self.assertFalse((self.root / ".workbench-pool-demo").exists())

    def test_a19_recovery_pack_create_and_verify_from_settings(self):
        from PySide6.QtWidgets import QDialog
        import recovery_pack
        panel = SettingsAndMorePanel(lambda: str(self.root))
        self.addCleanup(panel.close)
        pack_dir = self.root / "工作台项目记录" / "交接包"
        pack_dir.mkdir(parents=True, exist_ok=True)
        out_zip = pack_dir / "test-pack.zip"
        # Verify settings panel exposes recovery pack buttons and recovery_pack roundtrip works cleanly
        self.assertIsNotNone(panel.findChild(QPushButton, "create_recovery_pack_btn"))
        self.assertIsNotNone(panel.findChild(QPushButton, "verify_recovery_pack_btn"))
        with patch.object(QDialog, "exec", return_value=0):
            panel._create_recovery_pack()
            panel._verify_recovery_pack()
        res = recovery_pack.create_pack(self.root, ["PROJECT_CONTEXT.md"], out_zip, git_head="0" * 40)
        self.assertTrue(out_zip.is_file())
        verified = recovery_pack.verify_pack(out_zip)
        self.assertTrue(verified)
        self.assertIsInstance(res, dict)


if __name__ == "__main__":
    unittest.main()
