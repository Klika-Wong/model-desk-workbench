"""Single-window Qt WebEngine host for the V6 loopback application."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
from pathlib import Path
import sys
import threading

from PySide6.QtCore import QEvent, QObject, QProcess, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QPushButton, QMainWindow, QMenu, QMessageBox
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

CORE = Path(__file__).resolve().parents[1] / "协作核心"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
from v6_server import ServerHandle
from desktop_chat_bridge import publish as publish_chat_bridge
from claude_connection import desktop_gateway, register_projects


class _DialogBridge(QObject):
    requested = Signal(object)
    connection_checked = Signal(str)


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
        self._usage_page_ready = False
        self._usage_pending = False
        self._pending_dialogs = []
        self._dialog_lock = threading.Lock()
        self.dialog_bridge = _DialogBridge(self)
        self.dialog_bridge.requested.connect(self._pick_directory, Qt.ConnectionType.QueuedConnection)
        self.server = ServerHandle(self.project, pick_directory=self.pick_directory)
        self.server.start()
        publish_chat_bridge(self.server.port, self.server.app.state.chat_key)
        self.dialog_bridge.connection_checked.connect(self.statusBar().showMessage)
        self.workbuddy_button = QPushButton("WorkBuddy 型号", self)
        self.workbuddy_button.clicked.connect(lambda: self._workbuddy_gui("list"))
        self.statusBar().addPermanentWidget(self.workbuddy_button)
        from connection_settings import ConnectionSettings
        self.connection_settings = ConnectionSettings(self)
        service = self.server.app.state.service
        from usage_tray import UsageTray
        self.usage_tray = UsageTray(self, service)
        self.usage_tray.details_requested.connect(self._open_usage_details)
        service.connect_claude_projects = self._connect_projects
        self._connect_projects([entry["path"] for entry in service.roots()])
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
        from first_use_settings import install_settings
        install_settings(self)
        self.view.loadStarted.connect(self._usage_loading)
        self.view.loadFinished.connect(self._usage_loaded)

    def _usage_loading(self):
        self._usage_page_ready = False

    def _usage_loaded(self, ok):
        self._usage_page_ready = ok
        if ok and self._usage_pending:
            self._open_usage_details()

    def _open_usage_details(self):
        self._usage_pending = not self._usage_page_ready
        if self._usage_pending:
            return
        path = json.dumps(str(self.server.app.state.service.active_project))
        self.page.runJavaScript(f"document.documentElement.dataset.trayUsage={path};"
                                "window.dispatchEvent(new Event('workbench:usage'))")

    def _workbuddy_gui(self, action, choice=None):
        process = QProcess(self)
        self.workbuddy_button.setEnabled(False)
        def failed():
            self.workbuddy_button.setEnabled(True)
            self.statusBar().showMessage("无法启动 WorkBuddy 控件读取程序")
            process.deleteLater()

        def finished(*_):
            self.workbuddy_button.setEnabled(True)
            try:
                result = json.loads(bytes(process.readAllStandardOutput()))
            except (ValueError, UnicodeError):
                self.statusBar().showMessage("WorkBuddy 控件读取失败")
                process.deleteLater()
                return
            process.deleteLater()
            if "error" in result:
                self.statusBar().showMessage(result["error"])
                if action == "list" and result["error"] == "WorkBuddy 主窗口未打开":
                    if QMessageBox.question(self, "WorkBuddy", "打开 WorkBuddy 桌面窗口？") == QMessageBox.StandardButton.Yes:
                        self._workbuddy_gui("open")
                return
            if action == "list" and result["options"]:
                options = result["options"]
                selected, ok = QInputDialog.getItem(
                    self, "WorkBuddy 型号", "当前型号：" + result["current"],
                    options, options.index(result["selected"]) if result["selected"] in options else -1, False)
                if ok and selected:
                    self._workbuddy_gui("select", selected)
            elif action == "select":
                self.statusBar().showMessage("WorkBuddy 当前型号：" + result["current"])
            elif action == "open":
                self.statusBar().showMessage("已打开 WorkBuddy，请在新任务界面读取型号")
            else:
                self.statusBar().showMessage("WorkBuddy 未列出可选型号")

        process.errorOccurred.connect(lambda error: failed() if error == QProcess.ProcessError.FailedToStart else None)
        process.finished.connect(finished)
        args = [str(CORE / "workbuddy_gui.py"), action]
        if choice:
            args.extend(["--choice", choice])
        process.start(str(Path(sys.executable).with_name("python.exe")), args)

    def _connect_projects(self, paths):
        threading.Thread(target=self._check_connections, args=(paths,), daemon=True).start()

    def _check_connections(self, paths):
        registrations = register_projects(self.project, paths)
        count = sum(state in ("registered", "existing") for state in registrations.values())
        gateway = desktop_gateway()
        labels = {"gateway_url_missing": "待配置地址", "profile_missing": "待配置",
                  "authentication_required": "目录需要客户端认证", "gateway_unreachable": "无法连接",
                  "catalog_reachable": "已读取目录", "catalog_unverified": "目录未验证",
                  "invalid_gateway_url": "地址格式错误"}
        label = labels.get(gateway["state"], "配置或目录无法读取")
        try:
            probe = subprocess.run(
                [str(Path(sys.executable).with_name("python.exe")), str(CORE / "workbuddy_gui.py"), "status"],
                capture_output=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            state = json.loads(probe.stdout)
            desktop = state.get("current") or state.get("error", "未读取")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            desktop = "未读取"
        if not self._closing:
            self.dialog_bridge.connection_checked.emit(
                f"Claude Code 项目连接已登记 {count}/{len(paths)}  ·  WorkBuddy 桌面：{desktop}  ·  Claude 推理网关：{label}")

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
                publish_chat_bridge(self.server.port, self.server.app.state.chat_key)
                self.server.app.state.service.connect_claude_projects = self._connect_projects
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
        self.workbench_theme = theme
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
        if (event.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and hasattr(self, "usage_tray") and self.usage_tray.icon.isSystemTrayAvailable()):
            QTimer.singleShot(0, lambda: self.hide() if self.isMinimized() else None)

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
