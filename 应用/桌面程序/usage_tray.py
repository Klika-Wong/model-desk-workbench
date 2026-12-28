"""Local usage snapshot for the Windows notification area."""
from datetime import date, datetime
from pathlib import Path
import threading
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QProgressBar,
                               QPushButton, QSizePolicy, QPlainTextEdit, QScrollArea, QComboBox, QSystemTrayIcon, QVBoxLayout)

from v6_store import ZONE
from interface_language import english, translate_widgets


class UsageTray(QFrame):
    refreshed = Signal(object)
    details_requested = Signal()
    activity_requested = Signal()
    decision_done = Signal(object, bool)

    def __init__(self, window, service):
        super().__init__(window, Qt.WindowType.Popup)
        self.window_host = window
        self.language = getattr(getattr(window, "reading_size", None), "language", "zh-CN")
        self.has_sample = False
        self.last_sample = None
        self.loading_panel = False
        self.service = service
        self.busy = False
        self._stopped = False
        self.setObjectName("UsageFlyout")
        self.setFixedWidth(416)
        self._panel_ready = False
        # Keep the direct actions, badge and permission notifications available
        # even when the popup and its text editors have never been displayed.
        self.active_rows = []
        self._selected_turn = None
        self.waiting = set()
        self.current_activity = None
        self.all_requests = []
        self.pending = []
        self.in_flight = None
        self.activity_button = QPushButton("查看运行任务", self)
        self.activity_button.clicked.connect(self.open_activity)
        self.activity_button.hide()
        self.task_list = QComboBox(self)
        self.task_list.setAccessibleName("运行任务")
        self.task_list.hide()
        self.task_list.currentIndexChanged.connect(self.change_task)
        self.detail_button = QPushButton("查看用量详情", self)
        self.detail_button.setObjectName("details")
        self.detail_button.clicked.connect(self.open_details)
        self.icon = QSystemTrayIcon(window.windowIcon(), window)
        self.icon.setToolTip(self.text("个人中台 · 今日用量"))
        menu = QMenu(window)
        self.activity_action = menu.addAction("查看运行任务", self.open_activity)
        self.activity_action.setVisible(False)
        menu.addAction("今日用量", self.open_panel)
        menu.addAction("打开工作台", self.restore)
        menu.addAction("收起到托盘", window.hide)
        menu.addSeparator()
        menu.addAction("退出工作台", self.exit_workbench)
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self.activated)
        self.icon.messageClicked.connect(self.open_activity)
        self.activity_timer = QTimer(self, interval=1500)
        self.activity_timer.timeout.connect(self.refresh_activity)
        self.activity_timer.start()
        self.icon.show()
        self.last_badge = None
        self.timer = QTimer(self, interval=60000)
        self.timer.timeout.connect(self.refresh)
        self.refreshed.connect(self.render)
        self.timer.start()
        QTimer.singleShot(0, self.refresh)

    def _ensure_panel(self):
        if self._panel_ready:
            return
        self.setStyleSheet("""
            #UsageFlyout { background:#181b1f; border:1px solid #393f48; font-size:13px; }
            #UsageFlyout QFrame#body, #UsageFlyout QFrame#rank, #UsageFlyout QScrollArea,
            #UsageFlyout QScrollArea > QWidget { background:#181b1f; border:none; }
            #UsageFlyout QPlainTextEdit, #UsageFlyout QComboBox { background:#111418; color:#e4ebf3;
                border:1px solid #414955; border-radius:5px; padding:5px; }
            #UsageFlyout QScrollBar:vertical { background:transparent; width:10px; margin:1px; }
            #UsageFlyout QScrollBar::handle:vertical { background:#566373; min-height:20px; border-radius:4px; }
            #UsageFlyout QScrollBar::handle:vertical:hover { background:#8493a5; }
            #UsageFlyout QScrollBar::add-line:vertical, #UsageFlyout QScrollBar::sub-line:vertical { height:0; }
            #UsageFlyout QScrollBar::add-page:vertical, #UsageFlyout QScrollBar::sub-page:vertical { background:transparent; }
            #UsageFlyout QComboBox QAbstractItemView { background:#20252b; color:#e4ebf3; }
            #UsageFlyout QPushButton#grantOnce { background:#376bd8; color:white; border-color:#487beb; }
            #UsageFlyout QLabel#request { color:#ffc273; font-weight:600; }
            #UsageFlyout QLabel#active { color:#91bcff; font-weight:600; }
            #UsageFlyout QPushButton:disabled { color:#7b8793; }
            #UsageFlyout QLabel { color:#f1f4f3; background:transparent; }
            #UsageFlyout QLabel[muted="true"] { color:#afbbbe; }
            #UsageFlyout QLabel#heading { font-size:17px; font-weight:600; }
            #UsageFlyout QLabel[figure="true"] { font-family:"Segoe UI"; font-size:22px; font-weight:600; }
            #UsageFlyout QFrame#metrics { background:#242931; border-radius:6px; }
            #UsageFlyout QProgressBar { background:#374345; border:0; border-radius:2px; }
            #UsageFlyout QProgressBar::chunk { background:#75a8fb; border-radius:2px; }
            #UsageFlyout QPushButton { background:transparent; color:#d9e2e2; border:1px solid #536166;
                                      border-radius:4px; padding:5px 10px; }
            #UsageFlyout QPushButton#details { background:#25344c; color:#b5d1ff; border-color:#344d74; }
            #UsageFlyout QPushButton:hover { border-color:#b4e6d8; }
            #UsageFlyout QPushButton:focus { border:2px solid #74bacd; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1,1,1,1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)
        self.body = QFrame()
        self.body.setObjectName("body")
        self.scroll.setWidget(self.body)
        box = QVBoxLayout(self.body)
        box.setContentsMargins(18, 15, 18, 14)
        box.setSpacing(7)
        self.activity_label = QLabel()
        self.activity_label.setTextFormat(Qt.TextFormat.PlainText)
        self.activity_label.setWordWrap(True)
        self.activity_label.hide()
        self.activity_label.setObjectName("active")
        self.activity_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top = QHBoxLayout()
        top.addWidget(self.activity_label, 1)
        top.addWidget(self.activity_button)
        box.addLayout(top)
        box.addWidget(self.task_list)
        self.task_summary = QLabel()
        self.task_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.task_summary.setWordWrap(True)
        self.task_summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.task_summary.hide()
        box.addWidget(self.task_summary)
        self.progress_text = QLabel()
        self.progress_text.setProperty("muted", True)
        self.progress_text.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_text.setWordWrap(True)
        self.progress_text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.progress_text.hide()
        box.addWidget(self.progress_text)
        self.step_button = QPushButton("展开步骤")
        self.step_button.setCheckable(True)
        self.step_button.toggled.connect(self.toggle_steps)
        self.step_button.hide()
        self.step_view = QPlainTextEdit()
        self.step_view.setReadOnly(True)
        self.step_view.setAccessibleName("执行步骤")
        self.step_view.setFixedHeight(138)
        self.step_view.hide()
        self.grant_status = QLabel()
        self.grant_status.setObjectName("active")
        self.grant_status.hide()
        self.revoke = QPushButton("撤回授权")
        self.revoke.clicked.connect(self.revoke_turn)
        self.revoke.hide()
        controls = QHBoxLayout()
        controls.addWidget(self.step_button)
        controls.addStretch()
        controls.addWidget(self.grant_status)
        controls.addWidget(self.revoke)
        box.addLayout(controls)
        box.addWidget(self.step_view)
        self.permission_box = QFrame()
        self.permission_box.setObjectName("metrics")
        panel = QVBoxLayout(self.permission_box)
        panel.setContentsMargins(10,8,10,10)
        self.request_list = QComboBox()
        self.request_list.setAccessibleName("待授权")
        self.request_list.currentIndexChanged.connect(self.select_request)
        panel.addWidget(self.request_list)
        self.request_title = QLabel()
        self.request_title.setObjectName("request")
        self.request_title.setTextFormat(Qt.TextFormat.PlainText)
        panel.addWidget(self.request_title)
        self.request_body = QPlainTextEdit()
        self.request_body.setReadOnly(True)
        self.request_body.setFixedHeight(100)
        self.request_body.setAccessibleName("请求详情")
        panel.addWidget(self.request_body)
        self.scope_hint = QLabel("仅限本轮可自动批准的操作，结束后失效。")
        self.scope_hint.setWordWrap(True)
        self.scope_hint.setProperty("muted", True)
        panel.addWidget(self.scope_hint)
        decisions = QHBoxLayout()
        self.grant_read = QPushButton("短时只读续权")
        self.grant_read.clicked.connect(lambda: self.decide(True, grant_scope="task_read"))
        self.grant_read.hide()
        self.grant_turn = QPushButton("本任务全部允许")
        self.grant_turn.clicked.connect(lambda: self.decide(True, whole_turn=True))
        self.reject = QPushButton("拒绝")
        self.grant = QPushButton("允许一次")
        self.grant.setObjectName("grantOnce")
        self.reject.clicked.connect(lambda: self.decide(False))
        self.grant.clicked.connect(lambda: self.decide(True))
        self.decision_done.connect(self.finish_decision)
        decisions.addStretch()
        decisions.addWidget(self.reject)
        decisions.addWidget(self.grant)
        decisions.addWidget(self.grant_read)
        decisions.addWidget(self.grant_turn)
        panel.addLayout(decisions)
        self.permission_box.hide()
        box.addWidget(self.permission_box)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        box.addWidget(self.feedback)
        head = QHBoxLayout()
        self.title = QLabel("今日用量")
        self.title.setObjectName("heading")
        self.date = QLabel()
        self.date.setProperty("muted", True)
        head.addWidget(self.title)
        head.addStretch()
        head.addWidget(self.date)
        self.project = QLabel("本机总量 · 下方模型排行不含自动审批")
        self.project.setTextFormat(Qt.TextFormat.PlainText)
        self.project.setProperty("muted", True)
        box.addLayout(head)
        box.addWidget(self.project)
        metrics = QFrame()
        metrics.setObjectName("metrics")
        grid = QGridLayout(metrics)
        grid.setContentsMargins(12, 8, 12, 9)
        self.calls, self.tokens = QLabel("—"), QLabel("—")
        for col, (value, name) in enumerate(((self.calls, "调用次数"), (self.tokens, "实测 Token"))):
            value.setProperty("figure", True)
            label = QLabel(name)
            if col == 0:
                self.count_title = label
                label.setText("用量记录")
            label.setProperty("muted", True)
            grid.addWidget(label, 0, col)
            grid.addWidget(value, 1, col)
            grid.setColumnStretch(col, 1)
        self.review_usage = QLabel()
        self.review_usage.setProperty("muted", True)
        self.review_usage.setWordWrap(True)
        self.review_usage.hide()
        grid.addWidget(self.review_usage, 2, 0, 1, 2)
        box.addWidget(metrics)
        self.rank = QFrame()
        self.rank.setObjectName("rank")
        rank_layout = QGridLayout(self.rank)
        rank_layout.setContentsMargins(0, 3, 0, 3)
        rank_layout.setColumnStretch(0, 1)
        self.rank_rows = []
        box.addWidget(self.rank)
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        self.detail.setProperty("muted", True)
        box.addWidget(self.detail)
        actions = QHBoxLayout()
        open_btn = QPushButton("打开工作台")
        open_btn.clicked.connect(self.restore)
        actions.addWidget(open_btn)
        actions.addStretch()
        actions.addWidget(self.detail_button)
        box.addLayout(actions)
        self._panel_ready = True
        self._translate_panel()

    def text(self, phrase):
        return english().get(phrase, phrase) if self.language == "en" else phrase

    def _translate_panel(self):
        translate_widgets(self, self.language)
        if self._panel_ready:
            self.count_title.setText("Usage records" if self.language == "en" else "用量记录")
            self.project.setText("Local totals · Top 8 models excluding auto-review" if self.language == "en"
                                 else "本机总量 · 下方模型排行不含自动审批")

    def set_language(self, language):
        self.language = language
        self._translate_panel()
        translate_widgets(self.icon.contextMenu(), language)
        if self.has_sample:
            self.paint_sample(self.last_sample)
        else:
            self.icon.setToolTip(self.text("个人中台 · 今日用量"))
        if self.loading_panel and self.isVisible():
            self.show_loading()
        if self.active_rows and self.isVisible() and self.current_activity:
            self.paint_activity()
        elif self.active_rows and not self.has_sample:
            self._update_activity_badge()

    def draw_badge(self, label, color):
        if self.last_badge != (label, color):
            icon = QIcon()
            for size in (16, 20, 24, 32, 48):
                pix = QPixmap(size, size)
                pix.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pix)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.scale(size / 32, size / 32)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(color))
                painter.drawRoundedRect(QRectF(0, 2, 32, 28), 6, 6)
                painter.setPen(QColor("#142d2a"))
                font = QFont("Segoe UI")
                font.setBold(True)
                font.setPixelSize(22 if len(label) < 3 else 15)
                painter.setFont(font)
                painter.drawText(QRectF(0, 0, 32, 32), Qt.AlignmentFlag.AlignCenter, label)
                painter.end()
                icon.addPixmap(pix)
            self.icon.setIcon(icon)
            self.last_badge = (label, color)

    def update_badge(self, calls, tokens, partial):
        self.draw_badge(str(calls) if calls < 100 else "99+", "#a6e0d0")
        token_label = self.text("未计量") if tokens is None else f"{tokens:,}"
        heading = self.text("个人中台 · 本机今日")
        totals = "records\nInput + output tokens: " if self.language == "en" else "条记录\n输入 + 输出 Token："
        self.icon.setToolTip(f"{heading} {calls:,} {totals}{token_label}" + (self.text("（部分记录）") if partial else ""))

    @staticmethod
    def _activity_summary(rows):
        # Even the lightweight server feed may reference the full step history.
        return [dict(turn=r["turn"], status=r.get("status"), waiting=r.get("waiting")) for r in rows]

    def refresh_activity(self, *, notify=True):
        # Explicit silent refreshes prepare the popup before show() runs.
        self._refresh_activity(notify=notify, detailed=self.isVisible() or not notify)

    def _refresh_activity(self, *, notify, detailed):
        if self._stopped:
            return
        if detailed:
            self._ensure_panel()
        feed = self.service.activity_feed(tray=True, details=True) if detailed else self.service.activity_feed(tray=True)
        if feed is None:
            return
        rows = feed["activity"]
        self.all_requests = feed.get("items", []) if detailed else []
        if not rows and not self.active_rows:
            return
        if detailed:
            rows = sorted(rows, key=lambda r: (r.get("status") == "idle_read_lease", not r.get("waiting")))
        else:
            rows = self._activity_summary(rows)
            if rows == self.active_rows:
                return
        prev_running = any(r.get("status") != "idle_read_lease" for r in self.active_rows)
        now_running = any(r.get("status") != "idle_read_lease" for r in rows)
        waiting = {r["turn"] for r in rows if r.get("waiting")}
        new_request = waiting - self.waiting
        self.waiting = waiting
        self.active_rows = rows
        self.activity_action.setVisible(now_running)
        if detailed:
            self._update_panel(self.active_rows, now_running)
            if self.isVisible():
                self.place()
        if not detailed or not rows:
            self._update_activity_badge()
        if notify and not self.window_host.isVisible() and (new_request or (prev_running and not now_running)):
            self.notify("任务等待授权，点击查看请求。" if new_request else "当前没有运行中的任务，点击查看工作台。")

    def _update_panel(self, rows, now_running):
        names = [(r["turn"], (self.text("待授权") + " · " if r.get("waiting") else
                              self.text("只读续权") + " · " if r.get("status") == "idle_read_lease" else "") +
                  Path(r["project"]).name + " · " + (r.get("task_title") or r.get("host", ""))) for r in rows]
        if names != [(self.task_list.itemData(i),self.task_list.itemText(i)) for i in range(self.task_list.count())]:
            old = self.task_list.currentData() if self.task_list.count() else self._selected_turn
            self.task_list.blockSignals(True)
            self.task_list.clear()
            for turn, name in names:
                self.task_list.addItem(name,turn)
            self.task_list.setCurrentIndex(max(0,self.task_list.findData(old)))
            self.task_list.blockSignals(False)
        self.task_list.setVisible(len(rows) > 1)
        self.step_button.setVisible(now_running)
        self.task_summary.setVisible(bool(rows))
        self.progress_text.setVisible(bool(rows))
        self.activity_label.setVisible(bool(rows))
        self.activity_button.setVisible(now_running)
        if rows:
            self.paint_activity()
        else:
            self.current_activity = None
            self.set_requests([])
            self.step_button.setChecked(False)
            self.step_view.clear()
            self.grant_status.hide()
            self.revoke.hide()

    def _update_activity_badge(self):
        count = sum(r.get("status") != "idle_read_lease" for r in self.active_rows)
        if count:
            heading = self.text("运行任务") + f" · {count}"
            if self.waiting:
                heading += " · " + self.text("待授权") + f" {sum(int(r.get('waiting') or 0) for r in self.active_rows)}"
        else:
            heading = self.text("只读续权生效中")
        if count or self.waiting:
            self.draw_badge("!" if self.waiting else "▶" + str(count) if count < 100 else "99+",
                            "#ffbe62" if self.waiting else "#7bccff")
            self.icon.setToolTip(heading[:120])
        elif self.has_sample:
            self._update_sample_badge(self.last_sample)
        elif self.last_badge is not None:
            self.last_badge = None
            self.icon.setIcon(self.window_host.windowIcon())
            self.icon.setToolTip(self.text("个人中台 · 今日用量"))
        return heading

    def paint_activity(self):
        self.activity_label.setText(self._update_activity_badge())
        current = next((r for r in self.active_rows if r["turn"] == self.task_list.currentData()), self.active_rows[0])
        if (self.current_activity or {}).get("turn") != current["turn"]:
            self.step_view.clear()
            self.step_button.setChecked(False)
            if self.in_flight is None:
                self.feedback.hide()
        self.current_activity = current
        self.set_requests([p for p in self.all_requests if p["project"] == current["project"]
                           and p["session"] == current.get("session") and p["workdir"] == current.get("workdir")
                           and (not p.get("turn") or p["turn"] == current["turn"])])
        turn_granted = bool(current.get("granted") and current.get("session"))
        read_granted = bool(current.get("read_granted") and current.get("session"))
        any_granted = turn_granted or read_granted
        self.grant_status.setVisible(any_granted)
        self.revoke.setVisible(any_granted)
        mins = max(1, int(((current.get("read_remaining_seconds") or 0) + 59) // 60)) if read_granted else 0
        if turn_granted and read_granted:
            self.grant_status.setText(self.text("已自动允许") + f" {current.get('automatic', 0)} · " + self.text("只读续权") + f" {mins}m")
            self.revoke.setText(self.text("撤回授权"))
        elif read_granted:
            self.grant_status.setText(self.text("只读续权") + f" {current.get('read_automatic', 0)} · {mins}m")
            self.revoke.setText(self.text("撤回只读续权"))
        elif turn_granted:
            self.grant_status.setText(self.text("已自动允许") + " " + str(current.get("automatic", 0)))
            self.revoke.setText(self.text("撤回授权"))
        is_idle_lease = current.get("status") == "idle_read_lease"
        self.step_button.setVisible(not is_idle_lease)
        if is_idle_lease:
            self.step_button.setChecked(False)
            self.step_view.hide()
        else:
            self.render_steps()
        name = current.get("task_title") or Path(current["project"]).name
        model = " · ".join(filter(None, (current.get("host"), current.get("model"))))
        if is_idle_lease:
            self.task_summary.setText(f"{name}\n{model}" if model else name)
            self.progress_text.setText(self.text("空闲 · 仅同任务低风险只读") + f"（{mins} min）")
            self.progress_text.setToolTip("")
        else:
            elapsed = int(max(0, time.time() - current.get("started", time.time())))
            self.task_summary.setText(f"{name}   ·   {elapsed//60:02}:{elapsed%60:02}\n{model}")
            steps = current.get("steps") or []
            status = self.text("待授权" if current.get("waiting") else "运行中")
            if current.get("waiting") and self.pending:
                status = self.waiting_step(self.request_list.currentIndex())
            elif steps:
                last = steps[-1]
                if not current.get("waiting"):
                    status = self.text({"completed":"已完成", "success":"已完成", "failed":"失败",
                                        "error":"失败", "cancelled":"已取消"}.get(last.get("status"), "运行中"))
                label = " ".join(str(last.get("label", "")).split())
                if current.get("waiting") and last.get("decision") != "waiting":
                    status = self.text("最近步骤")
                status += " · " + self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, 266)
            else:
                status += " · " + self.text("等待宿主回传步骤")
            self.progress_text.setText(status)
            self.progress_text.setToolTip("\n".join(str(s.get("label", "")) for s in steps[-6:]))

    def change_task(self):
        if self.active_rows:
            self.paint_activity()
            if self.isVisible():
                self.place()

    def toggle_steps(self, expanded):
        self.step_view.setVisible(expanded)
        self.render_steps()
        if self.isVisible():
            self.place()

    def render_steps(self):
        row = self.current_activity or {}
        steps = row.get("steps") or []
        expanded = self.step_button.isChecked()
        self.step_button.setText(self.text("收起步骤" if expanded else "展开步骤") + f" · {len(steps)}")
        if not expanded:
            return
        statuses = {"completed":"已完成", "success":"已完成", "failed":"失败", "error":"失败",
                    "cancelled":"已取消", "canceled":"已取消", "running":"执行中",
                    "pending":"待执行", "in_progress":"执行中", "unknown":"结果未确认"}
        decisions = {"waiting":"待授权", "allowed":"已允许", "automatic":"自动允许",
                     "denied":"已拒绝", "cancelled":"已取消", "unknown":"结果未确认"}
        lines = [self.text("仅显示部分步骤")] if row.get("omitted") else []
        for i, step in enumerate(steps, 1):
            decision = decisions.get(step.get("decision"))
            status = statuses.get(step.get("status"))
            if decision and status == "待执行":
                status = None
            labels = list(dict.fromkeys(x for x in (decision, status) if x))
            state = " · ".join(self.text(x) for x in labels) or self.text("未报告状态")
            title = " ".join(str(step.get("label") or "").split())
            lines.append(f"{i:02}  {state}    {title}")
        content = "\n\n".join(lines) if lines else self.text("等待宿主回传步骤")
        if self.step_view.toPlainText() != content:
            bar = self.step_view.verticalScrollBar()
            old, follow = bar.value(), bar.value() >= bar.maximum() - 2
            self.step_view.setPlainText(content)
            bar.setValue(bar.maximum() if follow else old)

    def set_requests(self, items):
        if self.pending == items:
            return
        receipts = {p.get("receipt") for p in self.pending}
        if self.in_flight is None and any(p.get("receipt") not in receipts for p in items):
            self.feedback.hide()
        old = self.request_list.currentData()
        self.pending = items
        self.request_list.blockSignals(True)
        self.request_list.clear()
        for i, req in enumerate(items, 1):
            self.request_list.addItem(f"{i}/{len(items)} · {Path(req['project']).name}", req.get("receipt"))
        self.request_list.setVisible(len(items) > 1)
        self.request_list.setCurrentIndex(max(0, self.request_list.findData(old)))
        self.request_list.blockSignals(False)
        self.select_request(self.request_list.currentIndex())

    def waiting_step(self, index):
        label = " ".join(str(self.pending[index]["title"]).split())
        return self.text("待授权") + " · " + self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, 266)

    def select_request(self, index):
        valid = 0 <= index < len(self.pending)
        self.permission_box.setVisible(valid)
        self.request_body.clear()
        if not valid:
            return
        self.progress_text.setText(self.waiting_step(index))
        req = self.pending[index]
        eligible = bool(req.get("can_grant") and req.get("turn"))
        read_eligible = bool(req.get("can_grant_read") and req.get("turn"))
        self.grant_turn.setVisible(eligible)
        self.grant_read.setVisible(read_eligible)
        self.scope_hint.setVisible(eligible or read_eligible)
        if read_eligible and eligible:
            self.scope_hint.setText(self.text("短时只读续权：15 分钟内仅放行同任务已声明源码单文件读取与只读 Ledger，随时可撤回；本任务全部允许仅限本轮。"))
        elif read_eligible:
            self.scope_hint.setText(self.text("短时只读续权：15 分钟内仅放行同任务已声明源码单文件读取与只读 Ledger，随时可撤回。"))
        else:
            self.scope_hint.setText(self.text("仅限本轮可自动批准的操作，结束后失效。"))
        self.request_title.setText(self.text("待授权") if (eligible or read_eligible) else
                                   self.text("待授权") + " · " + self.text("仅本次操作"))
        lines = [req["title"], req["project"]]
        if req["workdir"] != req["project"]:
            lines.append(req["workdir"])
        if req.get("detail") and req["detail"] != req["title"]:
            lines.append(req["detail"])
        self.request_body.setPlainText("\n".join(lines))
        ready = self.in_flight is None and bool(req.get("receipt"))
        choices = [o["id"] for o in req["options"] if o["kind"] == "allow_once"]
        once_ok = (ready and len(choices) == 1 and bool(choices[0]) and
                   sum(o["id"] == choices[0] for o in req["options"]) == 1)
        self.grant.setEnabled(once_ok)
        self.grant_turn.setEnabled(eligible and once_ok)
        self.grant_read.setEnabled(read_eligible and once_ok)
        self.reject.setEnabled(ready)

    def decide(self, allow, *, whole_turn=False, grant_scope=""):
        index = self.request_list.currentIndex()
        if self._stopped or self.in_flight is not None or not 0 <= index < len(self.pending):
            return
        req = self.pending[index]
        scope = grant_scope or ("turn" if whole_turn else "once")
        if scope == "turn" and (not allow or not req.get("can_grant") or not req.get("turn")):
            return
        if scope == "task_read" and (not allow or not req.get("can_grant_read") or not req.get("turn")):
            return
        kind = "allow_once" if allow else "reject_once"
        choice = next((o["id"] for o in req["options"] if o["kind"] == kind), None)
        if not req.get("receipt") or (allow and choice is None):
            return
        payload = {k: req[k] for k in ("project", "session", "workdir", "id", "receipt", "title", "detail")}
        payload.update(choice=choice, source="tray", scope=scope, turn=req.get("turn"))
        msg = ("已开启短时只读续权" if scope == "task_read"
               else "已允许本任务" if scope == "turn"
               else "已允许一次" if allow else "已拒绝")
        self.submit_decision(payload, msg)

    def revoke_turn(self):
        row = self.current_activity
        if not row or not (row.get("granted") or row.get("read_granted")):
            return
        payload = {k: row[k] for k in ("project", "workdir", "session", "turn") if k in row}
        if row.get("topic"):
            payload["topic"] = row["topic"]
        if row.get("read_granted") and not row.get("granted"):
            payload["scope"] = "task_read"
        self.submit_decision(dict(payload, source="tray", action="revoke"),
                             "已撤回只读续权" if payload.get("scope") == "task_read" else "已撤回授权")

    def submit_decision(self, payload, success):
        if self._stopped or self.in_flight is not None:
            return
        service = self.service
        self.in_flight = payload.get("receipt") or payload["turn"]
        self.task_list.setEnabled(False)
        self.revoke.setEnabled(False)
        self.permission_box.setEnabled(False)
        self.feedback.setText(self.text("正在提交…"))
        self.feedback.show()
        def submit():
            try:
                service.dispatch("POST", "agy/pending", {}, payload)
                message = success
                ok = True
            except Exception:
                message, ok = "未确认授权结果，请重新核对请求。", False
            try:
                self.decision_done.emit(message, ok)
            except RuntimeError:
                pass
        threading.Thread(target=submit, daemon=True).start()

    def finish_decision(self, message, ok):
        if self._stopped:
            return
        self.in_flight = None
        self.set_requests([])
        # Do not let the second click of a double-click approve the next request.
        QTimer.singleShot(500, self.enable_decisions)
        self.feedback.setText(self.text(message))
        self.feedback.setProperty("muted", ok)
        self._refresh_activity(notify=False, detailed=self.isVisible())
        if self.isVisible():
            self.place()
        else:
            self.set_requests([])

    def enable_decisions(self):
        if not self._stopped and self.in_flight is None:
            self.permission_box.setEnabled(True)
            self.task_list.setEnabled(True)
            self.revoke.setEnabled(True)

    def notify(self, message):
        if self.icon.isSystemTrayAvailable() and self.icon.supportsMessages():
            self.icon.showMessage(self.text("个人中台"), self.text(message), QSystemTrayIcon.MessageIcon.Information, 3500)

    def backgrounded(self):
        self.hide()
        self._refresh_activity(notify=False, detailed=False)
        self.notify("任务等待授权，点击查看请求。" if self.waiting else "任务继续在后台运行。点击通知或重新打开工作台查看。")

    def open_activity(self):
        if not self._stopped:
            self.restore()
            self.activity_requested.emit()

    def activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_panel()

    def open_panel(self):
        if self._stopped:
            return
        self._ensure_panel()
        self.feedback.hide()
        self.refresh_activity(notify=False)
        if self.waiting and self.task_list.currentData() not in self.waiting:
            self.task_list.setCurrentIndex(0)
        self.loading_panel = True
        self.show_loading()
        self.place()
        self.show()
        self.place()
        self.timer.start(15000)
        self.refresh()

    def show_loading(self):
        self.review_usage.hide()
        self.rank.hide()
        self.detail.show()
        self.calls.setText("—")
        self.tokens.setText("—")
        self.date.setText(datetime.now(ZONE).strftime(self.text("%m 月 %d 日")))
        self.detail.setText(self.text("正在读取今日用量…"))

    def place(self):
        rect = self.icon.geometry()
        screen = QGuiApplication.screenAt(rect.center()) if rect.isValid() else None
        screen = screen or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.setFixedWidth(min(area.width(), 416))
        self.body.layout().activate()
        width = self.width() - 20
        height = max(self.body.layout().heightForWidth(width), self.body.sizeHint().height())
        self.setFixedHeight(min(area.height(), height + 4))
        self.move(QPoint(max(area.left(), area.right() + 1 - self.width()),
                         max(area.top(), area.bottom() + 1 - self.height())))

    def stop(self):
        self._stopped = True
        self.activity_timer.stop()
        self.timer.stop()
        self.icon.hide()
        self.hide()

    def host_visibility(self, visible):
        if self._stopped or self.isVisible():
            return
        previous = self.timer.interval()
        interval = 60000 if visible else 300000
        if interval != previous:
            self.timer.start(interval)
            if visible:
                self.refresh()

    def refresh(self):
        if self._stopped or self.busy:
            return
        self.busy = True
        def read():
            try:
                result = self.service.company_usage.today()
            except Exception:
                result = None
            try:
                if not self._stopped:
                    self.refreshed.emit(result)
            except RuntimeError:
                pass  # Window closed during the read.
        threading.Thread(target=read, daemon=True).start()

    def ensure_rank_rows(self, needed):
        for i in range(len(self.rank_rows), needed):
            model, count, bar = QLabel(), QLabel(), QProgressBar()
            model.setTextFormat(Qt.TextFormat.PlainText)
            model.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            bar.setTextVisible(False)
            bar.setFixedSize(56, 4)
            self.rank.layout().addWidget(model, i, 0)
            self.rank.layout().addWidget(bar, i, 1)
            self.rank.layout().addWidget(count, i, 2, Qt.AlignmentFlag.AlignRight)
            self.rank_rows.append((model, count, bar))

    @staticmethod
    def _sample_summary(result):
        if result is None:
            return None
        return {key: result[key] for key in ("calls", "errors", "complete", "input", "output",
                                            "input_known", "output_known") if key in result}

    def render(self, result):
        self.busy = False
        if self._stopped:
            return
        self.has_sample = True
        self.last_sample = result if self.isVisible() else self._sample_summary(result)
        self.loading_panel = False
        self.paint_sample(result)

    def _update_sample_badge(self, result):
        if result is None or (result["errors"] and not result["calls"]):
            self.last_badge = None
            self.icon.setIcon(self.window_host.windowIcon())
            self.icon.setToolTip(self.text("暂时无法读取本机用量"))
        else:
            calls = result["calls"]
            complete = result["complete"]
            tokens = result["input"] + result["output"] if result["input_known"] or result["output_known"] else None
            self.update_badge(calls, tokens, complete < calls or result["errors"])

    def paint_sample(self, result):
        if self.active_rows:
            self._update_activity_badge()
        else:
            self._update_sample_badge(result)
        if not self.isVisible() or self.loading_panel:
            return
        self.review_usage.hide()
        if result is None or (result["errors"] and not result["calls"]):
            self.calls.setText("—")
            self.tokens.setText("—")
            self.detail.setText(self.text("暂时无法读取本机用量"))
            self.rank.hide()
            self.detail.show()
        elif "companies" in result:
            calls = result["calls"]
            complete = result["complete"]
            tokens = result["input"] + result["output"] if result["input_known"] or result["output_known"] else None
            day = date.fromisoformat(result["day"])
            counts = {}
            reviews = review_tokens = review_complete = 0
            for item in result["companies"]:
                for row in item["models"]:
                    name = row["model"]
                    if name == "codex-auto-review" and row.get("host", "Codex") == "Codex":
                        reviews += row["calls"]
                        review_tokens += (row.get("input") or 0) + (row.get("output") or 0)
                        review_complete += row.get("complete", 0)
                        continue
                    counts[name] = counts.get(name, 0) + row["calls"]
            en = self.language == "en"
            if reviews:
                known = review_complete == reviews
                value = f"{review_tokens:,}" if known else "—"
                tasks = calls - reviews
                rest = f"{tokens - review_tokens:,}" if known and tokens is not None and complete == calls else "—"
                self.review_usage.setText(
                    (f"Other records  {tasks:,}  ·  {rest} Token\nCodex auto-review  {reviews:,}  ·  {value} Token" if en
                     else f"非审批记录  {tasks:,} 条  ·  {rest} Token\nCodex 自动审批  {reviews:,} 条  ·  {value} Token"))
                self.review_usage.setToolTip("Local usage records, not a bill." if en else "上方为本机实测总量，含自动审批。记录数不代表付费请求数。")
                self.review_usage.show()
            models = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:8]
            self.date.setText(day.strftime(self.text("%m 月 %d 日")))
            self.calls.setText(f"{calls:,}")
            self.tokens.setText("—" if tokens is None else f"{tokens:,}")
            self.ensure_rank_rows(len(models))
            for i, (model, count, bar) in enumerate(self.rank_rows):
                for widget in (model, count, bar):
                    widget.setVisible(i < len(models))
                if i < len(models):
                    name, n = models[i]
                    model.setText(model.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, self.width() - 165))
                    model.setToolTip(name)
                    count.setText(f"{n:,} {self.text('次')}")
                    bar.setValue(round(100 * n / max(1, calls - reviews)))
            self.rank.setVisible(bool(models))
            self.detail.setVisible(not calls or complete < calls or bool(result["errors"]))
            self.detail.setText(f"{calls - complete} {self.text('次调用缺少完整 Token 计量').lstrip()}" if calls else self.text("今日暂无调用记录"))
            if result["errors"]:
                separator = ", " if self.language == "en" else "、"
                self.detail.setText(self.text("部分来源读取失败：") + (" " if self.language == "en" else "") + separator.join(result["errors"]))
        self.place()

    def showEvent(self, event):
        self._ensure_panel()
        super().showEvent(event)

    def hideEvent(self, event):
        if not self._panel_ready:
            return super().hideEvent(event)
        if not self._stopped:
            self.timer.start(60000 if self.window_host.isVisible() and not self.window_host.isMinimized() else 300000)
        self.active_rows = self._activity_summary(self.active_rows)
        self.last_sample = self._sample_summary(self.last_sample)
        self.loading_panel = False
        self.all_requests = []
        self._selected_turn = self.task_list.currentData()
        # A busy service may skip the first refresh on reopen. Never show stale data.
        self._update_panel([], False)
        self.progress_text.setToolTip("")
        self.progress_text.clear()
        self.task_summary.clear()
        super().hideEvent(event)

    def restore(self):
        if self._stopped:
            return
        self.hide()
        if self.window_host.isMinimized():
            self.window_host.showNormal()
        self.window_host.show()
        self.window_host.raise_()
        self.window_host.activateWindow()

    def exit_workbench(self):
        self.restore()
        self.window_host.request_exit()

    def open_details(self):
        self.restore()
        self.details_requested.emit()
