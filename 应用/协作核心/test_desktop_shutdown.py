"""Late desktop work must not access a stopped service or a deleted page."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "桌面程序"))
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid
import v6_window
from v6_server import ServerHandle


class DesktopShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(v6_window.WorkbenchV6Window, "_connect_projects"))
        self.enterContext(patch.object(v6_window, "ServerHandle", side_effect=lambda project, **kw:
            ServerHandle(project, hosts_override={}, **(kw | {"desktop_chat": False}))))
        self.window = v6_window.WorkbenchV6Window(Path(self.folder))
        self.window.show()

    def tearDown(self):
        self.window.server.stop()
        self.window._saving_page = False
        self.window._page_saved_for_close = True
        self.window.close()
        deadline = time.monotonic() + 10
        while self.window.isVisible() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertFalse(self.window.isVisible())
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_late_load_and_save_after_page_destroyed(self):
        self.window._page_saved_for_close = True
        self.window.close()
        deadline = time.monotonic() + 10
        while self.window.isVisible() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(self.window.page))
        self.window._usage_page_ready = True
        continued = Mock()
        for name, callback in (
            ("load", lambda: self.window._usage_loaded(False)),
            ("save", lambda: self.window._save_page(continued)),
            ("usage", self.window._open_usage_details),
        ):
            with self.subTest(callback=name):
                callback()
                self.assertFalse(self.window._saving_page)
        continued.assert_not_called()

    def test_close_stops_tray_polling_and_ignores_late_results(self):
        tray = self.window.usage_tray
        self.window._begin_close()
        with self.subTest(action="timer"):
            self.assertFalse(tray.timer.isActive())
        tray.busy = False
        with self.subTest(action="new read"), patch("usage_tray.threading.Thread") as worker:
            tray.refresh()
            worker.assert_not_called()
        with self.subTest(action="late result"), patch.object(tray.icon, "setToolTip") as update:
            tray.render(None)
            update.assert_not_called()
        with self.subTest(action="hidden popup"):
            tray.show()
            tray.hide()
            self.assertFalse(tray.timer.isActive())

    def test_inflight_tray_read_finishes_without_publishing_after_close(self):
        tray = self.window.usage_tray
        ready, release = threading.Event(), threading.Event()
        workers, delivered = [], []
        thread_class = threading.Thread
        def thread(**kw):
            worker = thread_class(**kw)
            workers.append(worker)
            return worker
        def read():
            ready.set()
            if not release.wait(5):
                raise TimeoutError("fixture read was not released")
            return None
        tray.refreshed.connect(delivered.append)
        with patch.object(tray.service.company_usage, "today", side_effect=read) as query, \
                patch("usage_tray.threading", SimpleNamespace(Thread=thread)):
            try:
                tray.refresh()
                self.assertTrue(ready.wait(3))
                self.window._begin_close()
            finally:
                release.set()
                for worker in workers:
                    worker.join(3)
            self.assertTrue(all(not worker.is_alive() for worker in workers))
            self.app.processEvents()
            self.assertEqual(query.call_count, 1)
            self.assertEqual(delivered, [])

    def test_normal_tray_hide_still_polls_and_restores(self):
        tray = self.window.usage_tray
        tray.show()
        tray.hide()
        self.assertTrue(tray.timer.isActive())
        self.window.hide()
        tray.restore()
        self.assertTrue(self.window.isVisible())



if __name__ == "__main__":
    unittest.main()
