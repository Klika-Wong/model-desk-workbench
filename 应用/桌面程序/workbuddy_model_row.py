"""WorkBuddy desktop model control for its entry in the discovered programs list."""
import json
from pathlib import Path
import sys

from PySide6.QtCore import QProcess, QSettings, QTimer, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QPushButton,
                               QVBoxLayout)

from first_use_widgets import ElidedLabel
from interface_language import english


class WorkBuddyModelRow(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('ProgramCard')
        self.settings = QSettings("PersonalWorkbench", "DesktopV6")
        self.action = None
        self.picker = None
        self.timed_out = False
        self.process = QProcess(self)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.expire)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(5)
        line = QHBoxLayout()
        self.name = QLabel("WorkBuddy")
        self.name.setObjectName("ProgramName")
        line.addWidget(self.name)
        self.availability = QLabel()
        self.availability.setObjectName("Detail")
        line.addWidget(self.availability)
        line.addStretch()
        self.open_button = QPushButton("打开 WorkBuddy")
        self.open_button.clicked.connect(lambda: self.start("open"))
        self.open_button.hide()
        line.addWidget(self.open_button)
        self.button = QPushButton("切换型号")
        self.button.setAccessibleName("切换 WorkBuddy 型号")
        self.button.clicked.connect(lambda: self.start("list"))
        line.addWidget(self.button)
        layout.addLayout(line)
        self.model = ElidedLabel()
        layout.addWidget(self.model)
        self.notice = QLabel()
        self.notice.setObjectName("Notice")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.model_name = self.settings.value("workbuddy/lastReadModel", "", type=str)
        self.model_prefix = "上次读取："
        self.notice_text = ""
        self.set_language("zh-CN")

    def text(self, phrase):
        return english().get(phrase, phrase) if self.language == "en" else phrase

    def set_language(self, language):
        self.language = language
        self.model.set_value(self.text(self.model_prefix) + self.model_name if self.model_name else self.text("当前型号：未读取"))
        self.button.setText(self.text("正在同步…" if self.action else "切换型号"))
        self.message(self.notice_text)
        if self.picker is not None:
            self.picker.setWindowTitle(self.text("切换 WorkBuddy 型号"))
            self.picker.setLabelText(self.text("当前型号：") + self.model_name)

    def message(self, text):
        self.notice_text = text
        text = self.text(text)
        self.notice.setText(text)
        self.notice.setVisible(bool(text))
        self.notice.setToolTip(text)
        self.updateGeometry()

    def record_model(self, name):
        self.model_name = name
        self.model_prefix = "当前型号："
        self.model.set_value(self.text(self.model_prefix) + name)
        self.settings.setValue("workbuddy/lastReadModel", name)

    def idle(self):
        self.action = None
        self.button.setText(self.text("切换型号"))
        self.button.setEnabled(True)

    def start(self, action, choice=None):
        if self.action is not None:
            return
        self.action = action
        self.timed_out = False
        self.button.setEnabled(False)
        self.button.setText(self.text("正在同步…"))
        self.open_button.hide()
        self.message("")
        script = Path(__file__).resolve().parents[1] / "协作核心" / "workbuddy_gui.py"
        args = [str(script), action]
        if choice is not None:
            args.extend(["--choice", choice])
        self.timeout.start(15000)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        self.process.start(str(pythonw) if pythonw.is_file() else sys.executable, args)

    def expire(self):
        self.timed_out = True
        self.process.kill()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.timeout.stop()
            self.idle()
            self.message("无法启动 WorkBuddy 控件读取程序。")

    def finished(self, code, _status):
        self.timeout.stop()
        action = self.action
        raw = bytes(self.process.readAllStandardOutput())
        if action is None:
            return
        self.idle()
        if self.timed_out:
            self.message("读取 WorkBuddy 超时，请重试。")
            return
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeError):
            result = {}
        if not isinstance(result, dict):
            result = {}
        if code or not result or result.get("error"):
            reason = str(result.get("error") or "WorkBuddy 控件读取失败，请重试。")
            self.open_button.setVisible(reason == "WorkBuddy 主窗口未打开")
            self.message(reason)
            return
        if action == "open":
            self.message("已请求打开 WorkBuddy。进入新任务界面后可再点「切换型号」。")
            return
        current = result.get("current")
        if not isinstance(current, str) or not current or (action == "select" and result.get("verified") is not True):
            self.message("未能回读确认，请查看 WorkBuddy 当前型号后重试。")
            return
        self.record_model(current)
        if action == "list":
            options = result.get("options")
            if not options or not isinstance(options, list) or not all(isinstance(option, str) for option in options):
                self.message("WorkBuddy 未列出可选型号。")
                return
            self.action = "choose"
            self.button.setText(self.text("正在同步…"))
            self.button.setEnabled(False)
            picker = QInputDialog(self)
            self.picker = picker
            picker.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            picker.setWindowTitle(self.text("切换 WorkBuddy 型号"))
            picker.setLabelText(self.text("当前型号：") + current)
            picker.setComboBoxItems(options)
            selected = result.get("selected") if result.get("selected") in options else current
            combo = picker.findChild(QComboBox)
            combo.setCurrentIndex(options.index(selected) if selected in options else -1)
            def chosen(outcome):
                self.picker = None
                self.idle()
                if outcome == QDialog.DialogCode.Accepted:
                    self.start("select", picker.textValue())
            picker.finished.connect(chosen)
            picker.open()
            ok = picker.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
            ok.setEnabled(combo.currentIndex() >= 0)
            combo.currentIndexChanged.connect(lambda index: ok.setEnabled(index >= 0))

    def stop(self):
        self.timeout.stop()
        if self.picker is not None:
            self.picker.reject()
        self.idle()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(1000)
