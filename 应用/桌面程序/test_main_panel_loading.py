"""Exercise launch.py's runpy contract without opening any windows or services."""
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import PySide6.QtWidgets


ENTRY = str(Path(__file__).with_name("main.py"))
PANELS = ("panels_files", "panels_memory_clean", "panels_settings", "panels_stages",
          "panels_tasks_clean", "panels_usage", "panels_pool", "panels_feedback")


class NativeReached(Exception):
    pass


class NativeBase:
    def __init__(self):
        raise NativeReached


class MainPanelLoadingTests(TestCase):
    def entry(self):
        with patch.object(PySide6.QtWidgets, "QMainWindow", NativeBase):
            entry = runpy.run_path(ENTRY)["main"]
        entry.__globals__.update(QApplication=Mock(return_value=Mock(**{"exec.return_value": 0})),
                                 WorkerExitGuard=Mock(return_value=Mock(**{"workers.return_value": []})),
                                 QSettings=Mock(return_value=Mock(**{"value.return_value": "light"})))
        return entry

    def launch(self, entry, *args, v6=None, v5=None):
        with patch.object(sys, "platform", "test"), patch.object(sys, "argv", [ENTRY, *args]), \
                patch.dict(sys.modules, {"v6_window": v6, "web_shell": v5}):
            return entry()

    def test_default_run_path_works_without_v5_and_keeps_settings(self):
        with patch.dict(sys.modules, dict.fromkeys(PANELS)):
            entry = self.entry()
            host = Mock()
            self.assertEqual(self.launch(entry, v6=SimpleNamespace(WorkbenchV6Window=host)), 0)
            host.return_value.show.assert_called_once()
            from first_use_settings import open_settings
            self.assertTrue(callable(open_settings))
            self.assertNotIn("SettingsAndMorePanel", entry.__globals__)

    def test_native_and_fallback_load_legacy_settings_and_workers(self):
        for args in (("--native",), (), ("--v5-web",)):
            with self.subTest(args=args):
                entry = self.entry()
                with self.assertRaises(NativeReached):
                    self.launch(entry, *args)
                for name in ("WorkspaceScanJob", "MemoryQueryJob", "SettingsAndMorePanel"):
                    self.assertTrue(callable(entry.__globals__[name]))

    def test_v5_web_receives_native_factory(self):
        entry = self.entry()
        shell = Mock()
        self.assertEqual(self.launch(entry, "--v5-web", v5=SimpleNamespace(WebShellWindow=shell)), 0)
        shell.return_value.show.assert_called_once()
        self.assertIs(shell.call_args.args[1], entry.__globals__["WorkbenchMainWindow"])
        with self.assertRaises(NativeReached):
            shell.call_args.args[1]()

    def test_imported_names_remain_available(self):
        from main import (CollaborationPoolPanel, FilesAndRulesPanel, MemoryCleanPanel, MemoryQueryJob,
                          SettingsAndMorePanel, StagesPanel, TasksCleanPanel, UsageCalendarPanel,
                          WorkspaceScanJob, WorkerExitGuard, WorkbenchMainWindow)
        for symbol in (FilesAndRulesPanel, MemoryCleanPanel, MemoryQueryJob, SettingsAndMorePanel,
                       StagesPanel, TasksCleanPanel, UsageCalendarPanel, WorkspaceScanJob, WorkerExitGuard,
                       WorkbenchMainWindow):
            self.assertTrue(callable(symbol))
        self.assertTrue(CollaborationPoolPanel is None or callable(CollaborationPoolPanel))
