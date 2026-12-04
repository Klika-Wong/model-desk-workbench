"""Single-window Qt WebEngine host for the V6 loopback application."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys
import threading

from PySide6.QtCore import QEvent, QObject, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMenu, QMessageBox
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

CORE = Path(__file__).resolve().parents[1] / "协作核心"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
from v6_server import ServerHandle


class _DialogBridge(QObject):
    requested = Signal(object)


def make_workbench_context_menu(page, parent) -> QMenu:
    """Build an application menu without browser navigation or source actions."""
    menu = QMenu(parent)
    for action, label in ((QWebEnginePage.WebAction.Copy, "复制"),
                          (QWebEnginePage.WebAction.SelectAll, "全选")):
        page_action = page.action(action)
        if page_action is not None:
            page_action.setText(label)
            menu.addAction(page_action)
    if not menu.isEmpty():
        menu.addSeparator()
    menu.addAction("刷新工作台")
    return menu


class _Page(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, main_frame):
        if url.scheme() in ("http", "https") and url.host() == "127.0.0.1":
            return True
        if url.scheme() in ("http", "https") and kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            QDesktopServices.openUrl(url)
        return False


class WorkbenchV6Window(QMainWindow):
    def __init__(self, project=None, parent=None):
        super().__init__(parent)
        self.project = Path(project or Path(__file__).resolve().parents[1])
        self.setWindowTitle("个人中台 · V6")
        ico = Path(__file__).resolve().parent / "app.ico"
        if ico.is_file():
            self.setWindowIcon(QIcon(str(ico)))
        self.resize(1440, 920)
        self.setMinimumSize(980, 680)
        self._closing = False
        self._pending_dialogs = []
        self._dialog_lock = threading.Lock()
        self.dialog_bridge = _DialogBridge(self)
        self.dialog_bridge.requested.connect(self._pick_directory, Qt.ConnectionType.QueuedConnection)
        self.server = ServerHandle(self.project, pick_directory=self.pick_directory)
        self.server.start()
        # An unnamed profile is memory-only; authentication does not survive exit.
        self.profile = QWebEngineProfile(self)
        self.view = QWebEngineView(self)
        self.page = _Page(self.profile, self.view)
        self.page.setBackgroundColor(QColor("#11151c"))
        self.view.setPage(self.page)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_context_menu)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
        self.setCentralWidget(self.view)
        self._url = QUrl(f"http://127.0.0.1:{self.server.port}/?nonce={self.server.auth_nonce}")
        self._load_timer = QTimer(self)
        self._load_timer.timeout.connect(self._load_ready)
        self._load_timer.start(25)
        self._theme_timer = QTimer(self)
        self._theme_timer.timeout.connect(self._sync_theme)
        self._theme_timer.start(1500)
        self.view.loadFinished.connect(lambda ok: self._sync_theme())

    def _show_context_menu(self, position):
        """Replace browser chrome actions with workbench-only actions."""
        menu = make_workbench_context_menu(self.page, self.view)
        for action in menu.actions():
            if action.text() == "刷新工作台":
                action.triggered.connect(self.view.reload)
        menu.exec(self.view.mapToGlobal(position))
        menu.deleteLater()

    def _load_ready(self):
        if self.server.server.started:
            self._load_timer.stop()
            self.view.load(self._url)
        elif not self.server.thread.is_alive():
            self._load_timer.stop()
            answer = QMessageBox.critical(self, "启动失败", "本地工作台服务启动后已退出。",
                QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Close)
            if answer == QMessageBox.StandardButton.Retry:
                self.server.stop()
                self.server = ServerHandle(self.project, pick_directory=self.pick_directory).start()
                self._url = QUrl(f"http://127.0.0.1:{self.server.port}/?nonce={self.server.auth_nonce}")
                self._load_timer.start(25)
            else:
                self.close()

    def pick_directory(self):
        item = {"event": threading.Event(), "path": ""}
        with self._dialog_lock:
            if self._closing:
                return ""
            self._pending_dialogs.append(item)
        self.dialog_bridge.requested.emit(item)
        item["event"].wait(120)
        with self._dialog_lock:
            if item in self._pending_dialogs:
                self._pending_dialogs.remove(item)
        return item["path"]

    @Slot(object)
    def _pick_directory(self, item):
        if not self._closing and not item["event"].is_set():
            item["path"] = QFileDialog.getExistingDirectory(self, "选择项目目录", str(self.project))
        item["event"].set()

    def _sync_theme(self):
        if self._closing:
            return
        self.page.runJavaScript(
            "document.documentElement.dataset.theme || "
            "(document.documentElement.classList.contains('light') ? 'light' : 'dark')",
            self._title_theme)

    def _title_theme(self, theme):
        if self._closing or os.name != "nt":
            return
        dark = ctypes.c_int(0 if theme == "light" else 1)
        try:
            hwnd = int(self.winId())
            for attribute in (20, 19):
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        ctypes.c_void_p(hwnd), attribute, ctypes.byref(dark), ctypes.sizeof(dark)) == 0:
                    break
        except (OSError, AttributeError):
            pass

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._sync_theme()

    def closeEvent(self, event):
        if self.server.app.state.service.has_running():
            answer = QMessageBox.question(self, "任务正在运行", "仍有阶段正在运行。停止任务并关闭工作台？",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._closing = True
        self._load_timer.stop()
        self._theme_timer.stop()
        with self._dialog_lock:
            for item in self._pending_dialogs:
                item["event"].set()
        self.server.stop()
        self.view.stop()
        self.page.deleteLater()
        event.accept()


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    window = WorkbenchV6Window()
    window.show()
    sys.exit(app.exec())
