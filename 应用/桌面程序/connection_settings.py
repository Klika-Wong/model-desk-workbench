"""Settings and background checks for this Windows installation."""
from datetime import datetime
import hashlib
import os
import re
import threading
import time

from PySide6.QtCore import QSettings, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

import workbench_health as health
from interface_language import english, translate_widgets


class ConnectionSettings(QObject):
    ready = Signal(int, object)
    errors_changed = Signal(int)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.language = getattr(getattr(window, "reading_size", None), "language", "zh-CN")
        self.snapshot_lines = []
        self.status_message = ""
        self.dialog = QDialog(window)
        self.dialog.setWindowTitle("设置 · 本机连接检测")
        self.dialog.setMinimumWidth(470)
        layout = QVBoxLayout(self.dialog)
        self.toggle = QCheckBox("开启本机连接检测与 Codex 限流保护")
        self.toggle.setChecked(health.preference().is_file())
        layout.addWidget(self.toggle)
        self.project_connections = QLabel()
        self.project_connections.setWordWrap(True)
        self.project_connections.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.project_connections)
        self._controls_ready = False
        self.preferences = QSettings("PersonalWorkbench", "DesktopV5")
        self.acknowledged = set(self.preferences.value("diagnostics/read", [], type=list))
        self.displayed_ids = set()
        self.error_count = 0
        self.local_errors = []
        self.codex_errors = []
        self.active_errors = {}
        self.exe = None
        self.opened_at = None
        self.generation = 0
        self.busy = False
        self._stopped = False
        self.warned_until = 0
        self.timer = QTimer(self)
        self.timer.setInterval(30000)
        self.timer.timeout.connect(self.check)
        self.ready.connect(self.display, Qt.ConnectionType.QueuedConnection)
        self.toggle.toggled.connect(self.change)
        self.activate(self.toggle.isChecked())

    def _ensure_controls(self):
        # Background checks and unread counts do not require a text document.
        if self._controls_ready:
            return
        layout = self.dialog.layout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.refresh = QPushButton("立即检测")
        self.launch = QPushButton("打开 Antigravity 并检查窗口")
        actions = QHBoxLayout()
        actions.addWidget(self.refresh)
        actions.addWidget(self.launch)
        actions.addStretch()
        layout.addLayout(actions)
        history = QHBoxLayout()
        history.addWidget(QLabel("最近报错（最多 20 条）"), 1)
        self.mark_read = QPushButton("全部标为已读")
        self.mark_read.clicked.connect(self.mark_errors_read)
        history.addWidget(self.mark_read)
        layout.addLayout(history)
        self.error_view = QPlainTextEdit()
        self.error_view.setReadOnly(True)
        self.error_view.setMinimumHeight(145)
        self.error_view.setPlaceholderText("尚无报错记录")
        layout.addWidget(self.error_view)
        self.refresh.clicked.connect(self.check)
        self.launch.clicked.connect(self.open_agy)
        self._controls_ready = True
        self.refresh.setEnabled(self.toggle.isChecked())
        self.launch.setEnabled(bool(self.exe) and self.opened_at is None)
        self.set_language(self.language)
        self.render_errors()

    def show(self):
        from first_use_widgets import settings_style
        self._ensure_controls()
        reader = getattr(self.window, "reading_size", None)
        self.dialog.setStyleSheet(settings_style(getattr(self.window, "workbench_theme", "dark") == "light",
                                                 reader.value if reader is not None else 13))
        if reader is not None:
            self.set_language(reader.language)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        self.check()

    def set_language(self, language):
        self.language = language
        if not self._controls_ready:
            return
        translate_widgets(self.dialog, language)
        self.render_status()

    def text(self, value):
        if self.language != "en":
            return value
        phrases = english()
        if value in phrases:
            return phrases[value]
        if value.startswith("未找到本机日志 · "):
            return "Local log not found · " + value.split(" · ", 1)[1]
        recent = re.fullmatch(r"最近一次 429 为 ([0-9: -]+)，当前无已知等待窗口", value)
        if recent:
            return f"Last 429 at {recent[1]}. No known wait time."
        parts = value.split(" · ")
        def field(part):
            if part.startswith("最近记录 "):
                return "Last record " + part.removeprefix("最近记录 ")
            if part.endswith(" 后可重试"):
                return "Retry after " + part.removesuffix(" 后可重试")
            return phrases.get(part, part)
        return " · ".join(field(part) for part in parts)

    def render_status(self):
        if not self._controls_ready:
            return
        if self.snapshot_lines:
            lines = [f"{self.text(name)}　{self.text(value)}" for name,value in self.snapshot_lines]
            self.status.setText("\n\n".join(lines) + (f"\n{self.exe}" if self.exe else ""))
        else:
            self.status.setText(self.text(self.status_message))

    def set_message(self, value):
        self.snapshot_lines = []
        self.status_message = value
        self.render_status()

    def show_errors(self):
        self.show()
        self.error_view.setFocus()

    def record_error(self, title, detail):
        from network_monitor import issue
        issue("desktop",title)
        self.local_errors.insert(0, (int(time.time()), title, detail))
        del self.local_errors[20:]
        self.render_errors()

    def render_errors(self):
        events = sorted(self.codex_errors + self.local_errors, key=lambda row: row[0], reverse=True)[:20]
        if self._controls_ready:
            blocks = [f"{datetime.fromtimestamp(ts):%m-%d %H:%M:%S}　{title}\n{detail}"
                      for ts, title, detail in events]
            content = "\n\n".join(blocks)
            if content != self.error_view.toPlainText():
                self.error_view.setPlainText(content)
        self.displayed_ids = {hashlib.sha256(f"{ts}\0{title}\0{detail}".encode()).hexdigest()
                              for ts, title, detail in events}
        unread = len(self.displayed_ids - self.acknowledged)
        if self._controls_ready:
            self.mark_read.setEnabled(bool(unread))
        count = unread if self.toggle.isChecked() else 0
        if self.error_count != count:
            self.error_count = count
            self.errors_changed.emit(count)

    def mark_errors_read(self):
        self.acknowledged = self.displayed_ids.copy()
        self.preferences.setValue("diagnostics/read", sorted(self.acknowledged))
        self.render_errors()

    def change(self, enabled):
        try:
            health.set_enabled(enabled)
        except OSError:
            self.toggle.blockSignals(True)
            self.toggle.setChecked(not enabled)
            self.toggle.blockSignals(False)
            self.set_message("无法保存本机设置，请检查当前用户目录的写入权限。")
            return
        self.activate(enabled)

    def activate(self, enabled):
        self.generation += 1
        self.exe = None
        self.opened_at = None
        if self._controls_ready:
            self.launch.setEnabled(False)
        self.active_errors.clear()
        self.render_errors()
        if self._controls_ready:
            self.refresh.setEnabled(enabled)
        self.set_message("正在检测…" if enabled else "检测已关闭。开启后每 30 秒检查一次。")
        if enabled:
            self.timer.start()
            self.check()
        else:
            self.timer.stop()

    def stop(self):
        self._stopped = True
        self.timer.stop()

    def check(self):
        if self._stopped or self.busy or not self.toggle.isChecked():
            return
        self.busy = True
        generation = self.generation
        def run():
            data = health.snapshot()
            try:
                self.ready.emit(generation, data)
            except RuntimeError:
                pass  # Window was closed during the read.
        threading.Thread(target=run, daemon=True).start()

    def display(self, generation, data):
        self.busy = False
        if self._stopped:
            return
        if generation != self.generation:
            self.check()
            return
        deadline, codex = data["codex"]
        self.codex_errors = data.get("errors", [])
        self.exe, agy = data["agy"]
        issues = {}
        for name, status, action in (
            ("Dot", data["dot"], "请确认桌面端已打开，并核对系统代理及最近连接时间。"),
            ("系统代理", data["proxy"], "请检查代理程序是否运行，以及系统代理地址是否正确。"),
            ("Antigravity", agy, "请检查程序安装位置和桌面窗口状态。"),
            ("Codex", codex, "请核对本机日志目录和当前用户的读取权限。"),
        ):
            if any(marker in status for marker in ("本次检测不可用", "连接不可用", "端口连接失败",
                                                   "窗口无响应", "未找到桌面程序", "未找到本机日志")):
                # A new timestamp on the same Dot failure is still one incident.
                kind = status.split(" · ")[-1] if name == "Dot" else status
                issues[name] = kind
                if self.active_errors.get(name) != kind:
                    self.record_error(name + " · 检测异常", status + "。 " + action)
        self.active_errors = issues
        self.render_errors()
        if self.opened_at is not None:
            if agy == "桌面窗口有响应":
                self.opened_at = None
            elif time.monotonic() - self.opened_at >= 30:
                agy += " · 启动 30 秒后仍未确认窗口可用"
                self.record_error("Antigravity · 启动超时", agy + "。请检查桌面窗口或启动提示。")
                self.opened_at = None
            else:
                agy += " · 正在等待启动"
        self.snapshot_lines = [("Codex",codex), ("Dot",data["dot"]), ("系统代理",data["proxy"]), ("Antigravity",agy)]
        self.render_status()
        if self._controls_ready:
            self.launch.setEnabled(bool(self.exe) and self.opened_at is None)
        if deadline and deadline != self.warned_until:
            self.record_error("Codex · 限流保护", codex)
        self.warned_until = deadline

    def open_agy(self):
        if not self.exe or not self.toggle.isChecked():
            return
        try:
            os.startfile(str(self.exe))
        except OSError as exc:
            message = f"Windows 错误 {exc.winerror}。请检查程序路径和运行权限。"
            self.record_error("Antigravity · 启动失败", message)
            self.set_message(message)
            return
        self.opened_at = time.monotonic()
        if self._controls_ready:
            self.launch.setEnabled(False)
        self.set_message("已请求打开 Antigravity，正在等待桌面窗口…")
        QTimer.singleShot(3000, self.check)
        QTimer.singleShot(31000, self.check)
