"""Project-scoped retention settings for the desktop preferences dialog."""
import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QFrame, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from first_use_widgets import ElidedLabel
from interface_language import english, translate_widgets


MODES = (("manual", "仅手动清理"), ("quarterly", "每三个月清理"), ("custom", "自定义清理间隔"), ("never", "永不清理"))
GROUPS = {"runs": "执行记录", "tasks": "任务记录", "dialogues": "任务对话",
          "calls": "调用台账", "context": "上下文缓存", "feedback": "任务反馈", "native": "原生采集记录"}


class HistorySettings(QScrollArea):
    finished = Signal(str, object)

    def __init__(self, service, project):
        super().__init__()
        self.service = service
        self.project = Path(project)
        self.language = "zh-CN"
        self.state = self.preview = self.notice = None
        self.busy = False
        self.history = None
        self.archive_check = None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setObjectName("ProgramScroll")
        body = QWidget()
        body.setObjectName("SettingsPage")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 4, 0)
        self.setWidget(body)
        title = QLabel("当前项目")
        title.setObjectName("SectionTitle")
        layout.addWidget(title)
        layout.addWidget(ElidedLabel(str(self.project), middle=True, copy_label="复制完整路径"))
        form = self.policy_form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.mode = QComboBox()
        for mode, label in MODES:
            self.mode.addItem(label, mode)
        form.addRow("清理方式", self.mode)
        self.days = QSpinBox()
        self.days.setRange(1, 3650)
        self.days.setValue(90)
        form.addRow("保留天数", self.days)
        layout.addLayout(form)
        self.hint = self.label(layout)
        self.save = QPushButton("保存保留策略")
        self.save.clicked.connect(self.save_policy)
        layout.addWidget(self.save, 0, Qt.AlignmentFlag.AlignLeft)
        self.schedule = self.label(layout)
        title = self.manual_title = QLabel("手动清理")
        title.setObjectName("SectionTitle")
        layout.addSpacing(6)
        layout.addWidget(title)
        self.inspect = QPushButton("预览过期记录")
        self.inspect.clicked.connect(self.inspect_history)
        self.clean = QPushButton("清理预览中的记录…")
        self.clean.clicked.connect(self.confirm)
        layout.addWidget(self.inspect, 0, Qt.AlignmentFlag.AlignLeft)
        self.results = self.label(layout)
        layout.addWidget(self.clean, 0, Qt.AlignmentFlag.AlignLeft)
        self.status = self.label(layout)
        self.history_button = QPushButton()
        self.history_button.setCheckable(True)
        self.history_button.toggled.connect(self.toggle_history)
        layout.addWidget(self.history_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.history_list = QListWidget()
        self.history_list.setWordWrap(True)
        self.history_list.setMinimumHeight(150)
        self.history_list.setAccessibleName("历史任务缓存")
        layout.addWidget(self.history_list)
        self.archive_button = QPushButton("核验已授权的原生会话归档")
        self.archive_button.clicked.connect(self.check_archives)
        layout.addWidget(self.archive_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.archive_filter = QComboBox()
        self.archive_filter.addItems(["全部已授权会话", "仅已核验的活跃会话"])
        self.archive_filter.currentIndexChanged.connect(self.render_archives)
        layout.addWidget(self.archive_filter)
        self.archive_result = self.label(layout)
        from native_panel import NativePanel
        self.native_toggle = QPushButton("按 ID 核验分组、归档与公开问答")
        self.native_toggle.setCheckable(True)
        layout.addWidget(self.native_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.native_panel = NativePanel(service, self.project)
        self.native_panel.hide()
        self.native_toggle.toggled.connect(self.native_panel.setVisible)
        self.native_toggle.toggled.connect(self.native_panel.clear_result)
        layout.addWidget(self.native_panel)
        self.render_archives()
        layout.addStretch()
        self.finished.connect(self.complete, Qt.ConnectionType.QueuedConnection)
        self.mode.currentIndexChanged.connect(self.changed)
        self.days.valueChanged.connect(self.changed)
        self.render()

    @staticmethod
    def label(layout):
        label = QLabel()
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(label)
        return label

    def text(self, phrase):
        return english().get(phrase, phrase) if self.language == "en" else phrase

    def set_language(self, language):
        self.language = language
        translate_widgets(self, language)
        for i, (_, label) in enumerate(MODES):
            self.mode.setItemText(i, self.text(label))
        self.render()

    def parameters(self):
        return {"project": str(self.project), "days": self.days.value()}

    def showEvent(self, event):
        super().showEvent(event)
        if self.state is None and not self.busy:
            self.load()

    def load(self):
        self.start("load", "GET", "history/retention", {"project": str(self.project)})

    def start(self, operation, method, path, payload):
        if self.busy:
            return
        self.busy = True
        self.notice = ("正在处理…", {})
        self.render()
        def worker():
            try:
                value = self.service.dispatch(method, path, payload if method == "GET" else {},
                                              payload if method == "POST" else {})
                if operation != "clean" and Path(value["project"]) != self.project:
                    raise ValueError("项目已切换，请重新打开设置。")
            except Exception as exc:
                value = exc
            try:
                self.finished.emit(operation, value)
            except RuntimeError:
                pass  # The dialog closed before the operation finished.
        threading.Thread(target=worker, daemon=True).start()

    def changed(self):
        if self.mode.currentData() == "quarterly" and self.days.value() != 90:
            self.days.setValue(90)
        self.preview = self.notice = None
        self.render()

    def inspect_history(self):
        if self.state is None:
            self.load()
        else:
            self.start("preview", "POST", "history/preview", self.parameters())

    def check_archives(self):
        self.archive_check = None
        self.render_archives()
        self.start("archives", "POST", "history/native-session",
                   {"project": str(self.project), "action": "inventory"})

    def render_archives(self):
        result = self.archive_check
        self.archive_filter.setVisible(bool(result and result.get("sessions")))
        self.archive_result.setVisible(result is not None)
        if result is None:
            self.archive_result.clear()
            return
        from native_archive import display_lines
        if result.get("api") != "ok":
            self.archive_result.setText("WorkBuddy · 未知\nAntigravity CLI · 未知\nAntigravity 桌面端 · 未知")
            return
        lines = display_lines(result, active_only=bool(self.archive_filter.currentIndex()))
        self.archive_result.setText("\n".join(lines) or "此范围没有可显示的会话。")

    def toggle_history(self, checked):
        if checked:
            self.start("tasks", "GET", "history/tasks", {"project": str(self.project)})
        self.render()

    def save_policy(self):
        self.start("save", "POST", "history/retention", dict(self.parameters(), mode=self.mode.currentData()))

    def complete(self, operation, value):
        self.busy = False
        self.notice = None
        if isinstance(value, Exception):
            self.preview = None
            self.notice = ("操作失败。{error}", {"error": str(value)})
        elif operation in ("load", "save"):
            self.state = value
            policy = value["policy"]
            self.mode.setCurrentIndex(self.mode.findData(policy["mode"]))
            self.days.setValue(policy["days"])
            if operation == "save":
                self.preview = None
                self.notice = ("保留策略已保存。", {})
        elif operation == "archives":
            self.archive_check = value
            self.render_archives()
        elif operation == "tasks":
            self.history = value["items"]
        elif operation == "preview":
            self.preview = value
        elif operation == "clean":
            self.preview = None
            self.state["last_cleanup"] = value
            self.history = None
            self.history_button.setChecked(False)
            self.notice = ("已清理 {count} 条过期记录。", {"count": value["removed"]})
        self.render()

    def render(self):
        t = self.text
        mode = self.mode.currentData()
        ready = self.state is not None and not self.busy
        self.mode.setEnabled(ready)
        self.policy_form.setRowVisible(self.days, mode == "custom")
        self.days.setEnabled(ready and mode == "custom")
        cleanup_available = mode != "never" and (not self.state or self.state["policy"]["mode"] != "never")
        self.manual_title.setVisible(cleanup_available)
        self.inspect.setVisible(cleanup_available or self.state is None)
        self.save.setEnabled(ready and (self.state["policy"]["mode"] != mode or
            self.state["policy"]["days"] != self.days.value()))
        self.inspect.setEnabled(not self.busy and (cleanup_available or self.state is None))
        if self.state is None:
            self.inspect.setText(t("重新读取设置"))
        else:
            self.inspect.setText(t("预览过期记录"))
        hints = {"manual": "手动预览并清理超过 {days} 天的历史记录。",
                 "never": "永久保留此项目的历史记录和缓存。",
                 "quarterly": "每三个自然月清理一次，保留最近 90 天。",
                 "custom": "按所填天数执行清理，并保留最近相同天数的记录。"}
        self.hint.setText(t(hints[mode]).format(days=self.days.value()))
        schedule = []
        if self.state:
            next_at = self.state["policy"].get("next_at")
            last = self.state.get("last_cleanup")
            if next_at and mode == self.state["policy"]["mode"]:
                schedule.append(t("下次自动清理 {date}").format(date=next_at[:10]))
            if last:
                schedule.append(t("上次清理 {date} · {count} 条").format(date=last["at"][:10], count=last["removed"]))
        self.schedule.setText("\n".join(schedule))
        self.schedule.setVisible(bool(schedule))
        eligible = bool(self.preview and self.preview["eligible"])
        self.clean.setVisible(eligible)
        self.clean.setEnabled(ready and eligible)
        result = []
        if self.preview:
            p = self.preview
            result.append(t("早于 {date} · {count} 条可清理记录 · {size}").format(
                date=p["cutoff"][:10], count=p["eligible"], size=self.size(p["total_bytes"])))
            for group in p["groups"]:
                if group["count"]:
                    result.append(t("{group} · {count} 条 · {size}").format(
                        group=t(GROUPS.get(group["id"], group["id"])), count=group["count"], size=self.size(group["bytes"])))
        self.results.setText("\n".join(result))
        self.results.setVisible(bool(result))
        self.status.setText(t(self.notice[0]).format(**self.notice[1]) if self.notice else "")
        self.status.setVisible(bool(self.notice))
        self.archive_button.setEnabled(ready)
        self.history_button.setEnabled(ready)
        expanded = self.history_button.isChecked()
        self.history_button.setText(t("收起历史任务缓存" if expanded else "查看历史任务缓存"))
        self.history_list.setVisible(expanded)
        self.history_list.clear()
        if expanded and self.history is not None:
            if len(self.history) == 100:
                self.history_list.addItem(t("显示最近 100 项任务与宿主记录"))
            if not self.history:
                self.history_list.addItem(t("此项目还没有任务缓存记录。"))
            for record in self.history:
                def metric(name):
                    value = record.get(name)
                    return "—" if value is None else f"{value:,}"
                task = str(record["task"])
                title = t("{task} · {host} · {turns} 轮").format(task=task, host=record["host"], turns=record["turns"])
                usage = t("本地记录 {size} · 缓存读 / 写 {read} / {write} token").format(
                    size=self.size(record["bytes"]), read=metric("cache_read_tokens"), write=metric("cache_write_tokens"))
                item = QListWidgetItem(title + "\n" + usage)
                item.setToolTip(str(record.get("updated_at", "")))
                self.history_list.addItem(item)

    @staticmethod
    def size(value):
        for unit in ("B", "KiB", "MiB", "GiB"):
            if value < 1024 or unit == "GiB":
                return f"{value:g} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= 1024

    def confirm(self):
        if self.busy or not self.preview or not self.preview["eligible"]:
            return
        p = self.preview
        t = self.text
        box = QMessageBox(self)
        box.setWindowTitle(t("确认清理历史记录"))
        box.setIcon(QMessageBox.Icon.Warning)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(t("从「{project}」永久清理预览中的 {count} 条过期记录？").format(
            project=self.project.name, count=p["eligible"]))
        cancel = box.addButton(t("取消"), QMessageBox.ButtonRole.RejectRole)
        delete = box.addButton(t("确认清理"), QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is delete:
            self.start("clean", "POST", "history/cleanup", dict(self.parameters(), token=p["token"]))
