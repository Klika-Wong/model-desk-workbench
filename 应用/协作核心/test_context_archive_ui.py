"""Offscreen Qt checks for the memory page context-archive status strip and dialog.

Temporary projects + temporary QSettings; no real model or Gateway calls.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parent
ROOT = CORE.parent
for path in (str(CORE), str(ROOT / "桌面程序")):
    if path not in sys.path:
        sys.path.insert(0, path)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QDialog, QInputDialog, QLabel, QLineEdit,
        QListWidget, QPlainTextEdit, QPushButton,
    )
except ImportError as exc:  # pragma: no cover
    raise unittest.SkipTest("PySide6 desktop runtime unavailable") from exc

from context_archive import ContextArchive  # noqa: E402


class ContextArchiveUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        settings_dir = Path(self.tmp.name) / "settings"
        settings_dir.mkdir()
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(settings_dir))
        self.project = Path(self.tmp.name) / "proj"
        self.project.mkdir()

    def _panel(self):
        from panels_memory_clean import MemoryCleanPanel
        panel = MemoryCleanPanel(lambda: str(self.project))
        for _ in range(200):
            if getattr(panel, "_query_job", None) is None:
                break
            QTest.qWait(10)
        return panel

    def _find(self, dialog, cls, name):
        found = [w for w in dialog.findChildren(cls) if w.objectName() == name]
        self.assertTrue(found, f"missing widget {name}")
        return found[0]

    def test_status_strip_refreshes_counts_chars_and_unknown_token(self):
        archive = ContextArchive(self.project)
        archive.capture("abcd")
        child = archive.capture("child")
        archive.compress([child["id"]], "摘要")
        panel = self._panel()
        text = panel.context_status.text()
        self.assertIn("T0=2", text)
        self.assertIn("T1=1", text)
        self.assertIn("T2=0", text)
        self.assertIn("T3=0", text)
        self.assertIn("3 块", text)
        self.assertIn("Token 口径=未知", text)
        panel.close()

    def test_dialog_status_scope_filter_search_expand_and_compress_feedback(self):
        archive = ContextArchive(self.project)
        target = archive.capture("唯一目标原文", task_id="task-1", session_id="s1")
        archive.capture("另一任务内容", task_id="task-2", session_id="s1")

        panel = self._panel()

        def drive(dialog):
            status = self._find(dialog, QLabel, "context_status_strip")
            feedback = self._find(dialog, QLabel, "context_feedback")
            task_edit = self._find(dialog, QLineEdit, "context_task_edit")
            session_edit = self._find(dialog, QLineEdit, "context_session_edit")
            query = self._find(dialog, QLineEdit, "context_query_edit")
            matches = self._find(dialog, QListWidget, "context_matches")
            detail = self._find(dialog, QPlainTextEdit, "context_detail")
            search_btn = self._find(dialog, QPushButton, "context_search_btn")
            compress_btn = self._find(dialog, QPushButton, "context_compress_btn")

            self.assertIn("Token 口径=未知", status.text())
            task_edit.setText("task-1")
            session_edit.setText("s1")
            self.assertIn("共 1 块", status.text())

            query.setText("唯一目标")
            search_btn.click()
            self.assertEqual(matches.count(), 1)
            self.assertIn("命中 1 块", feedback.text())
            matches.setCurrentRow(0)
            matches.itemClicked.emit(matches.item(0))
            self.assertIn("唯一目标原文", detail.toPlainText())
            self.assertIn("未被修改", feedback.text())

            matches.item(0).setSelected(True)
            with patch.object(QInputDialog, "getText", return_value=("T1 摘要", True)):
                compress_btn.click()
            self.assertIn("T1", feedback.text())
            self.assertIn("不等于修改了 OpenCode 实时会话", feedback.text())
            self.assertIn("T1=1", status.text())
            self.assertEqual(archive.status(task_id="task-1", session_id="s1")["tier_counts"][1], 1)
            dialog.done(QDialog.DialogCode.Accepted)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", drive):
            self._find_btn(panel).click()
        panel.close()

    def _find_btn(self, panel):
        buttons = [w for w in panel.findChildren(QPushButton) if w.objectName() == "context_archive_btn"]
        self.assertTrue(buttons)
        return buttons[0]


if __name__ == "__main__":
    unittest.main()
