"""Local usage snapshot for the Windows notification area."""
from datetime import date, datetime
import threading

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QProgressBar,
                               QPushButton, QSizePolicy, QSystemTrayIcon, QVBoxLayout)

from v6_store import ZONE
from interface_language import english, translate_widgets


class UsageTray(QFrame):
    refreshed = Signal(object)
    details_requested = Signal()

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
        self.setFixedWidth(350)
        self.setStyleSheet("""
            #UsageFlyout { background:#202629; border:1px solid #465056; }
            #UsageFlyout QLabel { color:#f1f4f3; background:transparent; }
            #UsageFlyout QLabel[muted="true"] { color:#afbbbe; }
            #UsageFlyout QLabel#heading { font-size:17px; font-weight:600; }
            #UsageFlyout QLabel[figure="true"] { font-family:"Segoe UI"; font-size:24px; font-weight:600; }
            #UsageFlyout QFrame#metrics { background:#2c3538; border-radius:6px; }
            #UsageFlyout QProgressBar { background:#374345; border:0; border-radius:2px; }
            #UsageFlyout QProgressBar::chunk { background:#83c9b8; border-radius:2px; }
            #UsageFlyout QPushButton { background:transparent; color:#d9e2e2; border:1px solid #536166;
                                      border-radius:4px; padding:5px 10px; }
            #UsageFlyout QPushButton#details { background:#b4e6d8; color:#172c29; border-color:#b4e6d8; }
            #UsageFlyout QPushButton:hover { border-color:#b4e6d8; }
            #UsageFlyout QPushButton:focus { border:2px solid #74bacd; }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 15, 18, 14)
        box.setSpacing(7)
        head = QHBoxLayout()
        self.title = QLabel("今日用量")
        self.title.setObjectName("heading")
        self.date = QLabel()
        self.date.setProperty("muted", True)
        head.addWidget(self.title)
        head.addStretch()
        head.addWidget(self.date)
        self.project = QLabel("本机 · 调用次数前 8 个模型")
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
            label.setProperty("muted", True)
            grid.addWidget(label, 0, col)
            grid.addWidget(value, 1, col)
            grid.setColumnStretch(col, 1)
        box.addWidget(metrics)
        self.rank = QFrame()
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
        detail_btn = QPushButton("查看用量详情")
        detail_btn.setObjectName("details")
        detail_btn.clicked.connect(self.open_details)
        actions.addWidget(detail_btn)
        box.addLayout(actions)
        self.icon = QSystemTrayIcon(window.windowIcon(), window)
        self.icon.setToolTip(self.text("个人中台 · 今日用量"))
        menu = QMenu(window)
        menu.addAction("今日用量", self.open_panel)
        menu.addAction("打开工作台", self.restore)
        menu.addAction("收起到托盘", window.hide)
        menu.addSeparator()
        menu.addAction("退出工作台", self.exit_workbench)
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self.activated)
        self.icon.show()
        self.last_badge = None
        self.timer = QTimer(self, interval=60000)
        self.timer.timeout.connect(self.refresh)
        self.refreshed.connect(self.render)
        self.timer.start()
        QTimer.singleShot(0, self.refresh)

    def text(self, phrase):
        return english().get(phrase, phrase) if self.language == "en" else phrase

    def set_language(self, language):
        self.language = language
        translate_widgets(self, language)
        translate_widgets(self.icon.contextMenu(), language)
        if self.has_sample:
            self.paint_sample(self.last_sample)
        else:
            self.icon.setToolTip(self.text("个人中台 · 今日用量"))
        if self.loading_panel:
            self.show_loading()

    def update_badge(self, calls, tokens, partial):
        label = str(calls) if calls < 100 else "99+"
        if self.last_badge != label:
            icon = QIcon()
            for size in (16, 20, 24, 32, 48):
                pix = QPixmap(size, size)
                pix.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pix)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.scale(size / 32, size / 32)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#a6e0d0"))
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
            self.last_badge = label
        token_label = self.text("未计量") if tokens is None else f"{tokens:,}"
        heading = self.text("个人中台 · 本机今日")
        totals = self.text("次调用\n输入 + 输出 Token：").lstrip()
        self.icon.setToolTip(f"{heading} {calls:,} {totals}{token_label}" + (self.text("（部分记录）") if partial else ""))

    def activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_panel()

    def open_panel(self):
        if self._stopped:
            return
        self.loading_panel = True
        self.show_loading()
        self.place()
        self.show()
        self.place()
        self.timer.start(15000)
        self.refresh()

    def show_loading(self):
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
        self.setFixedWidth(min(area.width(), 350))
        self.layout().activate()
        self.adjustSize()
        self.move(QPoint(max(area.left(), area.right() + 1 - self.width()),
                         max(area.top(), area.bottom() + 1 - self.height())))

    def stop(self):
        self._stopped = True
        self.timer.stop()
        self.icon.hide()
        self.hide()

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

    def render(self, result):
        self.busy = False
        if self._stopped:
            return
        self.has_sample = True
        self.last_sample = result
        self.loading_panel = False
        self.paint_sample(result)

    def paint_sample(self, result):
        if result is None or (result["errors"] and not result["calls"]):
            result = None
            self.last_badge = None
            self.icon.setIcon(self.window_host.windowIcon())
            self.icon.setToolTip(self.text("暂时无法读取本机用量"))
        else:
            calls = result["calls"]
            complete = result["complete"]
            tokens = result["input"] + result["output"] if result["input_known"] or result["output_known"] else None
            self.update_badge(calls, tokens, complete < calls or result["errors"])
        if not self.isVisible():
            return
        if result is None:
            self.calls.setText("—")
            self.tokens.setText("—")
            self.detail.setText(self.text("暂时无法读取本机用量"))
            self.rank.hide()
            self.detail.show()
        else:
            day = date.fromisoformat(result["day"])
            counts = {}
            for item in result["companies"]:
                for row in item["models"]:
                    name = row["model"]
                    counts[name] = counts.get(name, 0) + row["calls"]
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
                    bar.setValue(round(100 * n / calls))
            self.rank.setVisible(bool(models))
            self.detail.setVisible(not calls or complete < calls or bool(result["errors"]))
            self.detail.setText(f"{calls - complete} {self.text('次调用缺少完整 Token 计量').lstrip()}" if calls else self.text("今日暂无调用记录"))
            if result["errors"]:
                separator = ", " if self.language == "en" else "、"
                self.detail.setText(self.text("部分来源读取失败：") + (" " if self.language == "en" else "") + separator.join(result["errors"]))
        self.place()

    def hideEvent(self, event):
        if not self._stopped:
            self.timer.start(60000)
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
        if self.window_host.close():
            self.icon.hide()
            QGuiApplication.quit()

    def open_details(self):
        self.restore()
        self.details_requested.emit()
