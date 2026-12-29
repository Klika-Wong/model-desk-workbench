"""Single-window Qt WebEngine host for the V6 loopback application."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
from pathlib import Path
import sys
import threading
from time import monotonic

from PySide6.QtCore import QEvent, QEventLoop, QFile, QIODevice, QObject, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPixmapCache
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMenu, QMessageBox, QPushButton
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineScript, QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

CORE = Path(__file__).resolve().parents[1] / "协作核心"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))
from interface_language import english
from v6_server import ServerHandle
from claude_connection import desktop_gateway, register_projects


def _limit_profile_cache(profile, mode):
    """Configure only the anonymous profile, before it has a live event stream."""
    if not profile.isOffTheRecord():
        return
    limit = {"balanced": 8, "economy": 4, "constrained": 2}.get(mode, 4) * 1024 * 1024
    current = profile.httpCacheMaximumSize()
    if current <= 0 or current > limit:
        profile.setHttpCacheMaximumSize(limit)


class _HiddenGraphics:
    """Lower disposable graphics budgets without suspending JS, SSE or approvals."""
    PIXMAP_KIB = 2048

    def __init__(self, host):
        self.host = host
        self.timer = QTimer(host)
        self.timer.setSingleShot(True)
        self.timer.setInterval(60000)
        self.timer.timeout.connect(self.reduce)
        self.previous_limit = self.previous_animation = None

    def visibility(self, visible):
        if visible or self.host._closing:
            self.restore()
        elif not self.timer.isActive():
            self.timer.start()

    def reduce(self):
        host = self.host
        if host._closing or (host.isVisible() and not host.isMinimized()):
            return
        # The pixmap cache is application-wide. Leave visible Qt dialogs alone.
        if (host._saving_page or not host._usage_page_ready or host.page.isVisible()
                or host.page.isLoading() or host.page.recentlyAudible()
                or any(w.isVisible() and not w.isMinimized() for w in QApplication.topLevelWidgets())):
            self.timer.start()
            return
        limit = QPixmapCache.cacheLimit()
        if limit > self.PIXMAP_KIB:
            self.previous_limit = limit
            QPixmapCache.setCacheLimit(self.PIXMAP_KIB)
        settings = host.page.settings()
        if hasattr(settings, "setImageAnimationPolicy"):  # Qt 6.8+
            disabled = QWebEngineSettings.ImageAnimationPolicy.Disallow
            if settings.imageAnimationPolicy() != disabled:
                self.previous_animation = settings.imageAnimationPolicy()
                settings.setImageAnimationPolicy(disabled)

    def restore(self):
        self.timer.stop()
        if self.previous_limit is not None and QPixmapCache.cacheLimit() == self.PIXMAP_KIB:
            QPixmapCache.setCacheLimit(self.previous_limit)
        if self.previous_animation is not None:
            settings = self.host.page.settings()
            if settings.imageAnimationPolicy() == QWebEngineSettings.ImageAnimationPolicy.Disallow:
                settings.setImageAnimationPolicy(self.previous_animation)
        self.previous_limit = self.previous_animation = None


def _configure_rendering():
    """Select the V6 scene graph once, before WebEngine creates its first view."""
    if sys.platform != "win32":
        return
    if any(os.environ.get(k) for k in ("QT_QUICK_BACKEND", "QSG_RHI_BACKEND", "QTWEBENGINE_CHROMIUM_FLAGS")):
        return
    if any(arg in ("--webEngineArgs", "-rhi", "-platform") for arg in sys.argv):
        return
    # Use a Qt API rather than changing the environment inherited by model processes.
    from display_preferences import low_memory_rendering
    if not low_memory_rendering():
        return
    try:
        from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
    except ImportError:
        return
    if not QQuickWindow.sceneGraphBackend():
        QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Software)


class _ThemeBridge(QObject):
    changed = Signal(str)

    @Slot(str)
    def report(self, theme):
        if theme in ("light", "dark"):
            self.changed.emit(theme)


class _DialogBridge(QObject):
    requested = Signal(object)
    connection_checked = Signal(str)


def make_workbench_context_menu(page, parent) -> QMenu:
    """Build an application menu without browser navigation or source actions."""
    menu = QMenu(parent)
    reader = getattr(parent.window(), "reading_size", None) if parent else None
    phrases = english() if getattr(reader, "language", "") == "en" else {}
    for action, label in ((QWebEnginePage.WebAction.Copy, "复制"),
                          (QWebEnginePage.WebAction.SelectAll, "全选")):
        page_action = page.action(action)
        if page_action is not None:
            page_action.setText(phrases.get(label, label))
            menu.addAction(page_action)
    if not menu.isEmpty():
        menu.addSeparator()
    menu.addAction(phrases.get("刷新工作台", "刷新工作台")).setData("reload")
    return menu


class _Page(QWebEnginePage):
    settings_requested = Signal()
    diagnostics_requested = Signal()
    agy_login_requested = Signal(QUrl)

    def acceptNavigationRequest(self, url, kind, main_frame):
        if (main_frame and kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
                and url.scheme() == "http" and url.host() == "127.0.0.1"
                and url.port() == self.url().port() and self.url().host() == url.host()):
            if url.path() == "/desktop/antigravity-login":
                self.agy_login_requested.emit(url)
                return False
            if url.path() == "/desktop/settings":
                self.settings_requested.emit()
                return False
            if url.path() == "/desktop/diagnostics":
                self.diagnostics_requested.emit()
                return False
        if url.scheme() == "http" and url.host() == "127.0.0.1" and url.port() == self.server_port:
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
        self._saving_page = False
        self._page_saved_for_close = False
        self._close_timer = QTimer(self)
        self._close_timer.timeout.connect(self._finish_close)
        self._usage_page_ready = False
        self._readiness_generation = 0
        self._usage_pending = False
        self._activity_pending = False
        self._pending_dialogs = []
        self._dialog_lock = threading.Lock()
        self._connection_lock = threading.Lock()
        self._connection_paths = {}
        self._connection_worker = False
        self.dialog_bridge = _DialogBridge(self)
        self.dialog_bridge.requested.connect(self._pick_directory, Qt.ConnectionType.QueuedConnection)
        self.server = ServerHandle(self.project, pick_directory=self.pick_directory, desktop_chat=True)
        self.server.start()
        QApplication.instance().aboutToQuit.connect(self._app_quitting)
        QApplication.instance().commitDataRequest.connect(self._commit_session, Qt.ConnectionType.DirectConnection)
        from connection_settings import ConnectionSettings
        self.connection_settings = ConnectionSettings(self)
        self.dialog_bridge.connection_checked.connect(self.connection_settings.project_connections.setText)
        service = self.server.app.state.service
        from usage_tray import UsageTray
        self.usage_tray = UsageTray(self, service)
        self.usage_tray.details_requested.connect(self._open_usage_details)
        self.usage_tray.activity_requested.connect(self._open_activity)
        service.connect_claude_projects = self._connect_projects
        self._connect_projects([service.active_project])
        # An unnamed profile is memory-only; authentication does not survive exit.
        _configure_rendering()
        self.profile = QWebEngineProfile(self)
        _limit_profile_cache(self.profile, service.resource_monitor.policy()["profile"])
        self.view = QWebEngineView(self)
        self.page = _Page(self.profile, self.view)
        self._graphics = _HiddenGraphics(self)
        from renderer_standby import RendererStandby
        self._standby = RendererStandby(self)
        self.page.server_port = self.server.port
        self.page.setBackgroundColor(QColor("#11151c"))
        self.page.renderProcessPidChanged.connect(
            lambda pid: self.server.app.state.service.resource_monitor.set_renderer_pids([pid]))
        self.view.setPage(self.page)
        self._last_renderer_restart = float("-inf")
        self._recovery_button = None
        self.page.renderProcessTerminated.connect(self._renderer_stopped)
        from display_preferences import ReadingSize
        self.reading_size = ReadingSize(self.view)
        self.reading_size.appearance_changed.connect(self._apply_labels)
        self._apply_labels()
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._show_context_menu)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.view.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
        self.setCentralWidget(self.view)
        self._url = QUrl(f"http://127.0.0.1:{self.server.port}/?nonce={self.server.auth_nonce}")
        self._load_timer = QTimer(self)
        self._load_timer.timeout.connect(self._load_ready)
        self._load_timer.start(25)
        self._install_theme_listener()
        self.page.agy_login_requested.connect(self._agy_login)
        self.page.settings_requested.connect(lambda: self._open_themed(self._open_settings))
        self.page.diagnostics_requested.connect(lambda: self._open_themed(self.connection_settings.show_errors))
        self.connection_settings.errors_changed.connect(self._publish_errors)
        self.view.loadStarted.connect(self._usage_loading)
        self.view.loadFinished.connect(self._usage_loaded)

    def _open_settings(self):
        from first_use_settings import open_settings
        open_settings(self)

    def _agy_login(self, url):
        from PySide6.QtCore import QUrlQuery
        from scoped_google_login import GoogleLogin
        from windows_project_scope import policy_file
        query = QUrlQuery(url)
        project, workdir, topic = (query.queryItemValue(key) for key in ("project", "workdir", "topic"))
        service = self.server.app.state.service
        if project != str(service.active_project):
            return
        with service._operation():
            self._login_current(service, project, workdir, topic, GoogleLogin, policy_file)

    def _login_current(self, service, project, workdir, topic, GoogleLogin, policy_file):
        chat = service.context()["agy"]
        with chat.lock:
            if ((chat.workdir, chat.topic) != (workdir, topic) or not chat.scoped
                    or chat.state["phase"] not in ("connecting", "error")
                    or not policy_file(project, workdir).is_file()):
                return
            route = chat.network_route
            chat.stop()
            revision = chat.serial
        dialog = GoogleLogin(project, workdir, self, route=route)
        if dialog.exec():
            with chat.lock:
                if chat.serial == revision and chat.state["phase"] == "offline" and project == str(service.active_project):
                    try:
                        chat.connect(dict(workdir=workdir, topic=topic, network_route=route))
                    except (ValueError, OSError) as exc:
                        chat.state.update(phase="error", error=str(exc))
        dialog.deleteLater()

    def _renderer_stopped(self, status, code):
        if self._closing:
            return
        self._invalidate_readiness()
        self._show_view_problem("界面渲染进程已退出", f"{status.name} ({code})")
        now = monotonic()
        if now - self._last_renderer_restart >= 60:
            self._last_renderer_restart = now
            QTimer.singleShot(100, self._reload_view)

    def _show_view_problem(self, message, details, *, english_message=None):
        lang = self.reading_size.language
        lookup = english() if lang == "en" else {}
        label = lookup.get(message, english_message or message) if lang == "en" else message
        self.connection_settings.record_error(label, details)
        if self._recovery_button is None:
            self._recovery_button = QPushButton(self)
            self._recovery_button.clicked.connect(self._reload_view)
            self.statusBar().addPermanentWidget(self._recovery_button)
        self.statusBar().showMessage(label)
        self._recovery_button.setText(lookup.get("重新载入界面", "重新载入界面"))
        self.statusBar().show()

    def _reload_view(self):
        if not self._closing:
            self.view.load(self._url)

    def _invalidate_readiness(self):
        self._usage_page_ready = False
        self._readiness_generation += 1
        return self._readiness_generation

    def _readiness_problem(self, details):
        self._show_view_problem("工作台页面未就绪，请重新载入", details,
                                english_message="The Workbench page is not ready. Reload the interface.")

    def _usage_loading(self):
        generation = self._invalidate_readiness()

        def navigation_timeout():
            if not self._closing and generation == self._readiness_generation:
                self._readiness_problem("navigation did not finish within 5 seconds")

        QTimer.singleShot(5000, navigation_timeout)

    def _usage_loaded(self, ok):
        if self._closing:
            return
        # Qt may have created the first renderer before the PID signal was connected.
        self.server.app.state.service.resource_monitor.set_renderer_pids([self.page.renderProcessPid()])
        # HTML load success alone does not mean React mounted. Conversely, a
        # native link intercepted by Qt can report failure with the shell intact.
        generation = self._invalidate_readiness()
        deadline = monotonic() + 5
        waiting = False

        def active():
            return (not self._closing and not self._usage_page_ready
                    and generation == self._readiness_generation)

        def restored(ok):
            if not active():
                return
            if not ok:
                self._readiness_generation += 1
                self._readiness_problem("draft recovery failed; reload to retry")
                return
            if self._recovery_button is not None:
                self.statusBar().hide()
            self._page_available(True)

        def observed(available):
            nonlocal waiting
            if active() and available is True and monotonic() < deadline:
                self._standby.restore_drafts(generation, restored)
            else:
                waiting = False

        def poll():
            nonlocal waiting
            if not active():
                return
            if monotonic() >= deadline:
                self._readiness_generation += 1
                details = "shell readiness timed out" if ok else "navigation did not mount the shell"
                self._readiness_problem(details)
                return
            QTimer.singleShot(200, poll)
            if not waiting:
                waiting = True
                self.page.runJavaScript("!!document.querySelector('.workspace-shell')", observed)

        poll()

    def _page_available(self, available):
        if self._closing or not available:
            return
        self._usage_page_ready = True
        self._publish_errors(self.connection_settings.error_count)
        if self._usage_pending:
            self._open_usage_details()
        if self._activity_pending:
            self._open_activity()

    @Slot(int)
    def _publish_errors(self, count):
        if self._usage_page_ready and not self._closing:
            self.page.runJavaScript(
                f"document.documentElement.dataset.desktopErrors='{count}';"
                "window.dispatchEvent(new Event('workbench:diagnostics'))")

    def _apply_labels(self):
        language = self.reading_size.language
        self.setWindowTitle("Personal Workbench · V6" if language == "en" else "个人中台 · V6")
        self.connection_settings.set_language(language)
        self.usage_tray.set_language(language)

    def _open_activity(self):
        if not self._closing:
            self._activity_pending = not self._usage_page_ready
            if self._activity_pending:
                return
            self.page.runJavaScript("window.dispatchEvent(new Event('workbench:activity'))")

    def _open_usage_details(self):
        if self._closing:
            return
        self._usage_pending = not self._usage_page_ready
        if self._usage_pending:
            return
        self.page.runJavaScript("document.documentElement.dataset.trayUsage='all';"
                                "window.dispatchEvent(new Event('workbench:usage'))")

    def _connect_projects(self, paths):
        with self._connection_lock:
            if self._closing:
                return
            self._connection_paths.update(dict.fromkeys(map(Path, paths)))
            if self._connection_worker or not self._connection_paths:
                return
            self._connection_worker = True
        try:
            threading.Thread(target=self._drain_connections, daemon=True).start()
        except RuntimeError:
            with self._connection_lock:
                self._connection_worker = False
            raise

    def _drain_connections(self):
        while True:
            with self._connection_lock:
                paths = list(self._connection_paths)
                if self._closing or not paths:
                    self._connection_worker = False
                    self._connection_paths.clear()
                    return
            try:
                self._check_connections(paths)
            except (OSError, ValueError, RuntimeError):
                if not self._closing:
                    self.dialog_bridge.connection_checked.emit("本机连接检测暂不可用")
            finally:
                with self._connection_lock:
                    for path in paths:
                        self._connection_paths.pop(path, None)

    def _check_connections(self, paths):
        if os.name != "nt":
            if not self._closing:
                self.dialog_bridge.connection_checked.emit("自动登记 Claude Code、WorkBuddy 桌面检测和网关检测仅支持 Windows。")
            return
        registrations = register_projects(self.project, paths, stopped=lambda: self._closing)
        if self._closing:
            return
        count = sum(state in ("registered", "existing") for state in registrations.values())
        gateway = desktop_gateway()
        labels = {"gateway_url_missing": "待配置地址", "profile_missing": "待配置",
                  "authentication_required": "目录需要客户端认证", "gateway_unreachable": "无法连接",
                  "catalog_reachable": "已读取目录", "catalog_unverified": "目录未验证",
                  "invalid_gateway_url": "地址格式错误"}
        label = labels.get(gateway["state"], "配置或目录无法读取")
        if self._closing:
            return
        desktop = self._workbuddy_status()
        if not self._closing:
            self.dialog_bridge.connection_checked.emit(
                f"Claude Code 项目连接已登记 {count}/{len(paths)}  ·  WorkBuddy 桌面：{desktop}  ·  Claude 推理网关：{label}")

    @staticmethod
    def _workbuddy_status():
        try:
            if os.name == "nt":
                import pywintypes
                import win32gui
                # Keep accessibility calls in the isolated helper, only when needed.
                try:
                    if not win32gui.FindWindow(None, "WorkBuddy"):
                        return "WorkBuddy 主窗口未打开"
                except pywintypes.error:
                    return "未读取"
            probe = subprocess.run(
                [str(Path(sys.executable).with_name("python.exe")), str(CORE / "workbuddy_gui.py"), "status"],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            state = json.loads(probe.stdout)
            return state.get("current") or state.get("error", "未读取")
        except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
            return "未读取"

    def _show_context_menu(self, position):
        """Replace browser chrome actions with workbench-only actions."""
        menu = make_workbench_context_menu(self.page, self.view)
        for action in menu.actions():
            if action.data() == "reload":
                action.triggered.connect(lambda: self._save_page(self.view.reload))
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
                self.server = ServerHandle(self.project, pick_directory=self.pick_directory, desktop_chat=True).start()
                self.page.server_port = self.server.port
                self.server.app.state.service.resource_monitor.set_renderer_pids([self.page.renderProcessPid()])
                from first_use import network
                if network()["gateway"]:
                    from workbuddy_gateway import start_desktop_gateway
                    start_desktop_gateway()
                self.usage_tray.service = self.server.app.state.service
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

    def _open_themed(self, show):
        def open_current(theme):
            if not self._closing:
                self._title_theme(theme)
                show()
        self.page.runJavaScript("document.documentElement.dataset.theme", open_current)

    def _install_theme_listener(self):
        world = QWebEngineScript.ScriptWorldId.ApplicationWorld.value
        channel = QWebChannel(self.page)
        bridge = _ThemeBridge(channel)
        bridge.changed.connect(self._title_theme)
        channel.registerObject("titleTheme", bridge)
        self.page.setWebChannel(channel, world)
        resource = QFile(":/qtwebchannel/qwebchannel.js")
        if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError("Qt WebChannel script unavailable")
        client = bytes(resource.readAll()).decode("utf-8")
        resource.close()
        script = QWebEngineScript()
        script.setName("workbench-title-theme")
        script.setWorldId(world)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setSourceCode(client + """
new QWebChannel(qt.webChannelTransport, channel => {
    const root = document.documentElement;
    const sync = () => channel.objects.titleTheme.report(root.dataset.theme || 'dark');
    new MutationObserver(sync).observe(root, {attributes: true, attributeFilter: ['data-theme']});
    sync();
});
""")
        self.page.scripts().insert(script)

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

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, "_graphics"):
            self._graphics.visibility(not self.isMinimized())
            self._standby.visibility(not self.isMinimized())
        if hasattr(self, "usage_tray"):
            self.usage_tray.host_visibility(not self.isMinimized())

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, "_graphics"):
            self._graphics.visibility(False)
            self._standby.visibility(False)
        if hasattr(self, "usage_tray"):
            self.usage_tray.host_visibility(False)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "usage_tray"):
            self.usage_tray.host_visibility(self.isVisible() and not self.isMinimized())
            if hasattr(self, "_graphics"):
                self._graphics.visibility(self.isVisible() and not self.isMinimized())
        if event.type() == QEvent.Type.PaletteChange:
            self._sync_theme()
        if (event.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and hasattr(self, "usage_tray") and self.usage_tray.icon.isSystemTrayAvailable()):
            QTimer.singleShot(0, lambda: self.hide() if self.isMinimized() else None)

    def _begin_close(self):
        self._closing = True
        self._graphics.restore()
        self._standby.visibility(True)
        self._standby.pending_drafts = None
        self.usage_tray.stop()
        self.connection_settings.stop()
        self._load_timer.stop()
        with self._dialog_lock:
            for item in self._pending_dialogs:
                item["event"].set()
        self.view.stop()

    def _commit_session(self, manager):
        if self._closing:
            return
        if self._saving_page:
            manager.cancel()
            return
        result = []
        loop = QEventLoop()
        def complete(saved):
            result.append(saved)
            loop.quit()
        self._save_page(lambda: complete(True), on_failure=lambda: complete(False))
        if not result:
            loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        if not result or not result[0]:
            manager.cancel()

    def _app_quitting(self):
        if not self._closing:
            self._begin_close()
        self.server.stop()

    def _finish_close(self):
        if not self.server.thread.is_alive():
            self.close()

    def _save_page(self, continuation, on_failure=None):
        if self._closing or self._saving_page:
            return
        if self._standby.asleep:
            # No renderer exists to answer the save callback. Only a pristine
            # page ever enters this state and no writes can start from it.
            continuation()
            return
        self._saving_page = True
        self.view.setEnabled(False)
        deadline = monotonic() + 15
        finished = False

        def checked(state):
            nonlocal finished
            if finished or self._closing:
                return
            if state == 'pending' and monotonic() < deadline:
                QTimer.singleShot(50, poll)
                return
            finished = True
            self._saving_page = False
            self.view.setEnabled(True)
            if state == 'saved' or (state in (None, '') and not self._usage_page_ready):
                continuation()
            elif on_failure is not None:
                on_failure()
            else:
                QMessageBox.warning(self, "画布尚未保存", "保存未完成，请检查连接后重试。")

        def poll():
            if finished or self._closing:
                return
            self.page.runJavaScript("document.documentElement.dataset.desktopSave", checked)

        QTimer.singleShot(15000, lambda: checked("failed"))
        self.page.runJavaScript("window.dispatchEvent(new Event('workbench:save'))", lambda _: poll())

    def _background(self):
        tray = self.usage_tray
        if tray.icon.isSystemTrayAvailable() and tray.icon.isVisible():
            self.hide()
            tray.backgrounded()
        else:
            self.showMinimized()

    def request_exit(self):
        if self._closing or self._saving_page:
            return
        busy = self.server.app.state.service.has_running()
        if busy:
            text = self.usage_tray.text
            answer = QMessageBox.question(self, text("任务正在运行"), text("退出将停止正在执行的任务和终端命令。确定退出工作台？"),
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._save_page(lambda: self._close_saved_page(confirmed=busy))

    def _close_saved_page(self, *, confirmed=False):
        if not self.server.app.state.service.prepare_exit(confirmed=confirmed):
            self._background()
            return
        self._page_saved_for_close = True
        self.close()

    def closeEvent(self, event):
        if self._saving_page:
            event.ignore()
            return
        if not self._closing and not self._page_saved_for_close:
            event.ignore()
            if self.server.app.state.service.has_running():
                self._background()
            else:
                self._save_page(self._close_saved_page)
            return
        if not self._closing:
            self._begin_close()
            self.setEnabled(False)
            self.setWindowTitle("个人中台 · 正在关闭")
            self.server.request_stop()
            if self.server.thread.is_alive():
                self._close_timer.start(100)
        if self.server.thread.is_alive():
            event.ignore()
            return
        self._close_timer.stop()
        self.server.stop()
        self.page.deleteLater()
        event.accept()


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    window = WorkbenchV6Window()
    window.show()
    sys.exit(app.exec())
