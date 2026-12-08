"""Settings and background checks for this Windows installation."""
from datetime import datetime
import os
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

import workbench_health as health


class ConnectionSettings(QObject):
    ready = Signal(int, object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.dialog = QDialog(window)
        self.dialog.setWindowTitle("设置 · 本机连接检测")
        self.dialog.setMinimumWidth(470)
        layout = QVBoxLayout(self.dialog)
        self.toggle = QCheckBox("开启本机连接检测与 Codex 限流保护")
        self.toggle.setChecked(health.preference().is_file())
        layout.addWidget(self.toggle)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.refresh = QPushButton("立即检测")
        self.launch = QPushButton("打开 Antigravity 并检查窗口")
        layout.addWidget(self.refresh)
        layout.addWidget(self.launch)
        layout.addWidget(QLabel("最近报错（最多 20 条）"))
        self.error_view = QPlainTextEdit()
        self.error_view.setReadOnly(True)
        self.error_view.setMinimumHeight(145)
        self.error_view.setPlaceholderText("尚无报错记录")
        layout.addWidget(self.error_view)
        self.badge = QPushButton(window)
        self.badge.setAccessibleName("查看最近报错")
        self.badge.clicked.connect(self.show_errors)
        window.statusBar().addPermanentWidget(self.badge)
        self.badge.hide()
        self.local_errors = []
        self.codex_errors = []
        self.active_errors = {}
        self.exe = None
        self.opened_at = None
        self.generation = 0
        self.busy = False
        self.warned_until = 0
        self.timer = QTimer(self)
        self.timer.setInterval(30000)
        self.timer.timeout.connect(self.check)
        self.ready.connect(self.display, Qt.ConnectionType.QueuedConnection)
        self.toggle.toggled.connect(self.change)
        self.refresh.clicked.connect(self.check)
        self.launch.clicked.connect(self.open_agy)
        self.activate(self.toggle.isChecked())

    def show(self):
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        self.check()

    def show_errors(self):
        self.show()
        self.error_view.setFocus()

    def record_error(self, title, detail):
        self.local_errors.insert(0, (int(time.time()), title, detail))
        del self.local_errors[20:]
        self.render_errors()

    def render_errors(self):
        events = sorted(self.codex_errors + self.local_errors, key=lambda row: row[0], reverse=True)[:20]
        blocks = [f"{datetime.fromtimestamp(ts):%m-%d %H:%M:%S}　{title}\n{detail}"
                  for ts, title, detail in events]
        content = "\n\n".join(blocks)
        if content != self.error_view.toPlainText():
            self.error_view.setPlainText(content)
        self.badge.setText(f"最近报错（{len(events)}）")
        self.badge.setVisible(bool(events) and self.toggle.isChecked())

    def change(self, enabled):
        try:
            health.set_enabled(enabled)
        except OSError:
            self.toggle.blockSignals(True)
            self.toggle.setChecked(not enabled)
            self.toggle.blockSignals(False)
            self.status.setText("无法保存本机设置，请检查当前用户目录的写入权限。")
            return
        self.activate(enabled)

    def activate(self, enabled):
        self.generation += 1
        self.exe = None
        self.opened_at = None
        self.launch.setEnabled(False)
        self.active_errors.clear()
        self.badge.setVisible(enabled and bool(self.error_view.toPlainText()))
        self.refresh.setEnabled(enabled)
        self.status.setText("正在检测…" if enabled else "检测已关闭。开启后每 30 秒检查一次。")
        if enabled:
            self.timer.start()
            self.check()
        else:
            self.timer.stop()

    def check(self):
        if self.busy or not self.toggle.isChecked():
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
        self.status.setText(f"Codex　{codex}\n\nDot　{data['dot']}\n\n系统代理　{data['proxy']}\n\nAntigravity　{agy}"
                            + (f"\n{self.exe}" if self.exe else ""))
        self.launch.setEnabled(bool(self.exe) and self.opened_at is None)
        if deadline and deadline != self.warned_until:
            self.window.statusBar().showMessage(codex, 15000)
        self.warned_until = deadline

    def open_agy(self):
        if not self.exe or not self.toggle.isChecked():
            return
        try:
            os.startfile(str(self.exe))
        except OSError as exc:
            message = f"Windows 错误 {exc.winerror}。请检查程序路径和运行权限。"
            self.record_error("Antigravity · 启动失败", message)
            self.status.setText(message)
            return
        self.opened_at = time.monotonic()
        self.launch.setEnabled(False)
        self.status.setText("已请求打开 Antigravity，正在等待桌面窗口…")
        QTimer.singleShot(3000, self.check)
        QTimer.singleShot(31000, self.check)
