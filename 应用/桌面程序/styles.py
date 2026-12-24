"""Codex-inspired clean light & dark graphite QSS themes and Diff highlighter."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QWidget

CLEAN_LIGHT_QSS = """
QMainWindow, QWidget {
    background-color: #f8f9fb;
    color: #20242b;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 14px;
}
QMainWindow#WorkbenchWindow, QMainWindow#WorkbenchWindow QWidget {
    background-color: #f8f9fb;
    color: #20242b;
}
QWidget#SideBar, QWidget#SideBar QWidget { background-color: #f3f5f8; }

/* Light navigation sidebar */
QFrame#SideBar {
    background-color: #f3f5f8;
    border-right: 1px solid #e4e7ec;
}
QFrame#SideBar QLabel {
    background: transparent;
    color: #667085;
    font-size: 12px;
    font-weight: 600;
}
QFrame#SideBar QLabel#BrandTitle {
    color: #20242b;
    font-size: 15px;
    font-weight: 700;
}
QFrame#SideBar QListWidget {
    background-color: transparent;
    border: none;
    color: #344054;
    font-size: 13.5px;
    outline: none;
}
QFrame#SideBar QListWidget::item {
    padding: 7px 10px;
    border-radius: 6px;
    margin-bottom: 2px;
}
QFrame#SideBar QListWidget::item:hover {
    background-color: #e9edf3;
}
QFrame#SideBar QListWidget::item:selected {
    background-color: #e4ebf8;
    color: #20242b;
    font-weight: 600;
}
QPushButton#SideActionBtn {
    background-color: #ffffff;
    color: #344054;
    border: 1px solid #d0d5dd;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    min-height: 26px;
}
QPushButton#SideActionBtn:hover {
    background-color: #f2f4f7;
}
QPushButton#NavBtn {
    background: transparent;
    color: #475467;
    border: none;
    border-radius: 6px;
    padding: 9px 12px;
    text-align: left;
    font-size: 14px;
    min-height: 36px;
}
QPushButton#NavBtn:hover {
    background-color: #e9edf3;
    color: #20242b;
}
QPushButton#NavBtn[active="true"] {
    background-color: #e4ebf8;
    color: #20242b;
    font-weight: 600;
}
QPushButton#NavBtn:disabled {
    color: #98a2b3;
    background: transparent;
}

/* Splitters */
QSplitter::handle {
    background-color: #e4e7ec;
}
QSplitter::handle:horizontal {
    width: 3px;
}
QSplitter::handle:vertical {
    height: 3px;
}
QSplitter::handle:hover {
    background-color: #3366cc;
}

/* Clean Top Bar */
QFrame#TopBar {
    background-color: #ffffff;
    border-bottom: 1px solid #e4e7ec;
}
QLabel#PageTitle {
    background: transparent;
    color: #20242b;
    font-size: 20px;
    font-weight: 700;
}
QLabel#Muted {
    background: transparent;
    color: #667085;
    font-size: 13px;
}
QLabel#StatusPill, QPushButton#StatusPill {
    background-color: #eef4ff;
    color: #2952a3;
    border: 1px solid #d0e0ff;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 12.5px;
    font-weight: 600;
    min-height: 26px;
}
QPushButton#StatusPill:hover {
    border-color: #3366cc;
}

/* Cards & Surfaces */
QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #e4e7ec;
    border-radius: 10px;
}
QLabel#CardTitle {
    background: transparent;
    color: #20242b;
    font-size: 15px;
    font-weight: 600;
}

/* Bottom Dock */
QFrame#BottomDock {
    background-color: #ffffff;
    border-top: 1px solid #e4e7ec;
}
QFrame#DockBar {
    background-color: #f3f5f8;
    border-bottom: 1px solid #e4e7ec;
}
QLabel#UnreadBadge {
    background-color: #eef4ff;
    color: #2952a3;
    border: 1px solid #c7d9ff;
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 600;
}
QPlainTextEdit#TerminalOutput {
    background-color: #101217;
    color: #e6e9f0;
    border: none;
    border-radius: 6px;
    padding: 8px 10px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12.5px;
}

/* Settings Sidebar */
QFrame#SettingsSide {
    background-color: #f3f5f8;
    border-right: 1px solid #e4e7ec;
}

/* Buttons (min touch target >= 34px) */
QPushButton {
    background-color: #ffffff;
    color: #20242b;
    border: 1px solid #d0d5dd;
    border-radius: 7px;
    padding: 6px 14px;
    min-height: 34px;
    font-size: 13.5px;
}
QPushButton:hover {
    background-color: #f2f4f7;
    border-color: #98a2b3;
}
QPushButton:disabled {
    color: #98a2b3;
    background-color: #f9fafb;
}
QPushButton#PrimaryBtn {
    background-color: #3366cc;
    border-color: #3366cc;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #2952a3;
    border-color: #2952a3;
}
QPushButton#DangerBtn {
    background-color: #fff5f5;
    border-color: #fecaca;
    color: #b91c1c;
}
QPushButton#DangerBtn:hover {
    background-color: #fee2e2;
}
QPushButton#SegBtn {
    background-color: #f2f4f7;
    border: 1px solid transparent;
    color: #475467;
    border-radius: 6px;
    padding: 4px 12px;
    min-height: 32px;
}
QPushButton#SegBtn[active="true"] {
    background-color: #ffffff;
    border: 1px solid #d0d5dd;
    color: #20242b;
    font-weight: 600;
}

/* Inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {
    background-color: #ffffff;
    color: #20242b;
    border: 1px solid #d0d5dd;
    border-radius: 7px;
    padding: 6px 10px;
    min-height: 32px;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border-color: #3366cc;
}

/* Lists & Trees */
QTreeWidget, QListWidget {
    background-color: #ffffff;
    color: #20242b;
    border: 1px solid #e4e7ec;
    border-radius: 8px;
    outline: none;
    padding: 4px;
}
QTreeWidget::item, QListWidget::item {
    padding: 6px 8px;
    border-radius: 5px;
}
QTreeWidget::item:hover, QListWidget::item:hover {
    background-color: #f2f4f7;
}
QTreeWidget::item:selected, QListWidget::item:selected {
    background-color: #eef4ff;
    color: #20242b;
    font-weight: 600;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #e4e7ec;
    border-radius: 8px;
    background: #ffffff;
}
QTabBar::tab {
    background: transparent;
    color: #667085;
    padding: 8px 16px;
    font-size: 13.5px;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:selected {
    color: #3366cc;
    font-weight: 600;
    border-bottom: 2px solid #3366cc;
}
QPushButton#UsageModelCard, QPushButton#UsageMetricCard {
    background: #ffffff;
    border: 1px solid #d0d5dd;
    border-radius: 10px;
    padding: 8px 12px;
    min-height: 38px;
}
QPushButton#UsageModelCard:checked, QPushButton#UsageMetricCard:checked {
    background: #eaf1ff;
    border: 2px solid #3366cc;
    color: #234b9a;
    font-weight: 600;
}

/* Calendar Heatmap Cells */
QPushButton#CalCell {
    border: 1px solid #e4e7ec;
    border-radius: 7px;
    background-color: #ffffff;
    color: #20242b;
    text-align: left;
    padding: 6px 8px;
    min-height: 58px;
    font-size: 12.5px;
}
QPushButton#CalCell:hover, QPushButton#CalCell:focus {
    border-color: #98a2b3;
}
QPushButton#CalCell[level="low"] {
    background-color: #eef4ff;
    border-color: #c7d9ff;
}
QPushButton#CalCell[level="mid"] {
    background-color: #d6e4ff;
    border-color: #9cbcff;
}
QPushButton#CalCell[level="high"] {
    background-color: #3366cc;
    border-color: #2952a3;
    color: #ffffff;
}
QPushButton#CalCell[level="unknown"] {
    background-color: #f3f4f6;
    color: #4b5563;
}
QPushButton#CalCell[selected="true"] {
    border: 2px solid #3366cc;
}
QPushButton#CompactBtn {
    min-height: 24px;
    padding: 2px 8px;
    font-size: 12px;
    border-radius: 6px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(143, 152, 168, 0.45);
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(102, 112, 133, 0.72);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    height: 0px;
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: rgba(143, 152, 168, 0.45);
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: rgba(102, 112, 133, 0.72);
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    width: 0px;
    background: transparent;
}
"""


CLEAN_DARK_QSS = """
QMainWindow, QWidget, QDialog {
    background-color: #131519;
    color: #e6e9f0;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 14px;
}
QMainWindow#WorkbenchWindow, QMainWindow#WorkbenchWindow QWidget {
    background-color: #131519;
    color: #e6e9f0;
}
QWidget#SideBar, QWidget#SideBar QWidget { background-color: #181b21; }

/* Dark graphite navigation sidebar */
QFrame#SideBar {
    background-color: #181b21;
    border-right: 1px solid #2d313c;
}
QFrame#SideBar QLabel {
    background: transparent;
    color: #9da5b4;
    font-size: 12px;
    font-weight: 600;
}
QFrame#SideBar QLabel#BrandTitle {
    color: #e6e9f0;
    font-size: 15px;
    font-weight: 700;
}
QFrame#SideBar QListWidget {
    background-color: transparent;
    border: none;
    color: #9da5b4;
    font-size: 13.5px;
    outline: none;
}
QFrame#SideBar QListWidget::item {
    padding: 7px 10px;
    border-radius: 6px;
    margin-bottom: 2px;
}
QFrame#SideBar QListWidget::item:hover {
    background-color: #252933;
    color: #e6e9f0;
}
QFrame#SideBar QListWidget::item:selected {
    background-color: #29354d;
    color: #e6e9f0;
    font-weight: 600;
}
QPushButton#SideActionBtn {
    background-color: #1e2128;
    color: #e6e9f0;
    border: 1px solid #3f4554;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    min-height: 26px;
}
QPushButton#SideActionBtn:hover {
    background-color: #262a33;
    border-color: #7aa2f7;
}
QPushButton#NavBtn {
    background: transparent;
    color: #9da5b4;
    border: none;
    border-radius: 6px;
    padding: 9px 12px;
    text-align: left;
    font-size: 14px;
    min-height: 36px;
}
QPushButton#NavBtn:hover {
    background-color: #252933;
    color: #e6e9f0;
}
QPushButton#NavBtn[active="true"] {
    background-color: #29354d;
    color: #e6e9f0;
    font-weight: 600;
}
QPushButton#NavBtn:disabled {
    color: #6e7687;
    background: transparent;
}

/* Splitters */
QSplitter::handle {
    background-color: #2d313c;
}
QSplitter::handle:horizontal {
    width: 3px;
}
QSplitter::handle:vertical {
    height: 3px;
}
QSplitter::handle:hover {
    background-color: #7aa2f7;
}

/* Dark Top Bar */
QFrame#TopBar {
    background-color: #1e2128;
    border-bottom: 1px solid #2d313c;
}
QLabel#PageTitle {
    background: transparent;
    color: #e6e9f0;
    font-size: 20px;
    font-weight: 700;
}
QLabel#Muted {
    background: transparent;
    color: #9da5b4;
    font-size: 13px;
}
QLabel#StatusPill, QPushButton#StatusPill {
    background-color: #25314d;
    color: #a6c1ff;
    border: 1px solid #48639c;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 12.5px;
    font-weight: 600;
    min-height: 26px;
}
QPushButton#StatusPill:hover {
    border-color: #7aa2f7;
}

/* Cards & Surfaces */
QFrame#Card {
    background-color: #1e2128;
    border: 1px solid #2d313c;
    border-radius: 10px;
}
QLabel#CardTitle {
    background: transparent;
    color: #e6e9f0;
    font-size: 15px;
    font-weight: 600;
}

/* Bottom Dock */
QFrame#BottomDock {
    background-color: #1e2128;
    border-top: 1px solid #2d313c;
}
QFrame#DockBar {
    background-color: #181b21;
    border-bottom: 1px solid #2d313c;
}
QLabel#UnreadBadge {
    background-color: #25314d;
    color: #a6c1ff;
    border: 1px solid #48639c;
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 600;
}
QPlainTextEdit#TerminalOutput {
    background-color: #101217;
    color: #e6e9f0;
    border: 1px solid #2d313c;
    border-radius: 6px;
    padding: 8px 10px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12.5px;
}

/* Settings Sidebar */
QFrame#SettingsSide {
    background-color: #181b21;
    border-right: 1px solid #2d313c;
}

/* Buttons */
QPushButton {
    background-color: #1e2128;
    color: #e6e9f0;
    border: 1px solid #3f4554;
    border-radius: 7px;
    padding: 6px 14px;
    min-height: 34px;
    font-size: 13.5px;
}
QPushButton:hover {
    background-color: #262a33;
    border-color: #7aa2f7;
}
QPushButton:disabled {
    color: #6e7687;
    background-color: #191c22;
}
QPushButton#PrimaryBtn {
    background-color: #7aa2f7;
    border-color: #7aa2f7;
    color: #131519;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #a6c1ff;
    border-color: #a6c1ff;
}
QPushButton#DangerBtn {
    background-color: #3c2224;
    border-color: #7f1d1d;
    color: #fda29b;
}
QPushButton#DangerBtn:hover {
    background-color: #532a2d;
}
QPushButton#SegBtn {
    background-color: #262a33;
    border: 1px solid transparent;
    color: #9da5b4;
    border-radius: 6px;
    padding: 4px 12px;
    min-height: 32px;
}
QPushButton#SegBtn[active="true"] {
    background-color: #1e2128;
    border: 1px solid #434959;
    color: #e6e9f0;
    font-weight: 600;
}

/* Inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {
    background-color: #171920;
    color: #e6e9f0;
    border: 1px solid #3f4554;
    border-radius: 7px;
    padding: 6px 10px;
    min-height: 32px;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #7aa2f7;
}
QComboBox QAbstractItemView {
    background-color: #1e2128;
    color: #e6e9f0;
    border: 1px solid #434959;
    selection-background-color: #29354d;
}

/* Lists & Trees */
QTreeWidget, QListWidget {
    background-color: #1e2128;
    color: #e6e9f0;
    border: 1px solid #2d313c;
    border-radius: 8px;
    outline: none;
    padding: 4px;
}
QTreeWidget::item, QListWidget::item {
    padding: 6px 8px;
    border-radius: 5px;
}
QTreeWidget::item:hover, QListWidget::item:hover {
    background-color: #262a33;
}
QTreeWidget::item:selected, QListWidget::item:selected {
    background-color: #29354d;
    color: #e6e9f0;
    font-weight: 600;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #2d313c;
    border-radius: 8px;
    background: #1e2128;
}
QTabBar::tab {
    background: transparent;
    color: #9da5b4;
    padding: 8px 16px;
    font-size: 13.5px;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:selected {
    color: #7aa2f7;
    font-weight: 600;
    border-bottom: 2px solid #7aa2f7;
}
QPushButton#UsageModelCard, QPushButton#UsageMetricCard {
    background: #1e2128;
    border: 1px solid #3f4554;
    border-radius: 10px;
    padding: 8px 12px;
    min-height: 38px;
    color: #e6e9f0;
}
QPushButton#UsageModelCard:checked, QPushButton#UsageMetricCard:checked {
    background: #25314d;
    border: 2px solid #7aa2f7;
    color: #a6c1ff;
    font-weight: 600;
}

/* Calendar Heatmap Cells */
QPushButton#CalCell {
    border: 1px solid #2d313c;
    border-radius: 7px;
    background-color: #1e2128;
    color: #e6e9f0;
    text-align: left;
    padding: 6px 8px;
    min-height: 58px;
    font-size: 12.5px;
}
QPushButton#CalCell:hover, QPushButton#CalCell:focus {
    border-color: #434959;
}
QPushButton#CalCell[level="low"] {
    background-color: #1d273b;
    border-color: #364b75;
}
QPushButton#CalCell[level="mid"] {
    background-color: #253657;
    border-color: #48639c;
}
QPushButton#CalCell[level="high"] {
    background-color: #3b5998;
    border-color: #7aa2f7;
    color: #ffffff;
}
QPushButton#CalCell[level="unknown"] {
    background-color: #191c22;
    color: #6e7687;
}
QPushButton#CalCell[selected="true"] {
    border: 2px solid #7aa2f7;
}
QPushButton#CompactBtn {
    min-height: 24px;
    padding: 2px 8px;
    font-size: 12px;
    border-radius: 6px;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(157, 165, 180, 0.35);
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(157, 165, 180, 0.65);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    height: 0px;
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: rgba(157, 165, 180, 0.35);
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: rgba(157, 165, 180, 0.65);
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    width: 0px;
    background: transparent;
}
"""


def get_theme_qss(theme_name: str) -> str:
    """Return the QSS stylesheet for 'light' or 'dark' theme."""
    if str(theme_name or "").strip().lower() == "dark":
        return CLEAN_DARK_QSS
    return CLEAN_LIGHT_QSS


class DiffHighlighter(QSyntaxHighlighter):
    """Unified diff red/green highlighter supporting light and dark palettes."""

    def __init__(self, parent=None, dark: bool = False):
        super().__init__(parent)
        self._dark = bool(dark)
        self.fmt_add = QTextCharFormat()
        self.fmt_del = QTextCharFormat()
        self.fmt_hunk = QTextCharFormat()
        self.fmt_hunk.setFontWeight(QFont.Weight.Bold)
        self.fmt_meta = QTextCharFormat()
        self._apply_palette()

    def _apply_palette(self) -> None:
        if self._dark:
            self.fmt_add.setForeground(QColor("#6ee7a8"))
            self.fmt_add.setBackground(QColor("#163329"))
            self.fmt_del.setForeground(QColor("#fda29b"))
            self.fmt_del.setBackground(QColor("#3c2224"))
            self.fmt_hunk.setForeground(QColor("#a6c1ff"))
            self.fmt_hunk.setBackground(QColor("#25314d"))
            self.fmt_meta.setForeground(QColor("#9da5b4"))
        else:
            self.fmt_add.setForeground(QColor("#166534"))
            self.fmt_add.setBackground(QColor("#dcfce7"))
            self.fmt_del.setForeground(QColor("#991b1b"))
            self.fmt_del.setBackground(QColor("#fee2e2"))
            self.fmt_hunk.setForeground(QColor("#2952a3"))
            self.fmt_hunk.setBackground(QColor("#eef4ff"))
            self.fmt_meta.setForeground(QColor("#667085"))

    def set_dark(self, dark: bool) -> None:
        """Switch highlighter colors between light and dark themes."""
        if bool(dark) == self._dark:
            return
        self._dark = bool(dark)
        self._apply_palette()
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        if text.startswith("+++") or text.startswith("---"):
            self.setFormat(0, len(text), self.fmt_meta)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self.fmt_hunk)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self.fmt_add)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self.fmt_del)


class UsageLineChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.series = []
        self.title = ""
        self.selected_date = None
        self.setMinimumHeight(255)

    def set_series(self, series, title):
        self.series = list(series)
        self.title = title
        self.update()

    def set_selected_date(self, selected_date):
        self.selected_date = selected_date
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.rect().adjusted(52, 40, -20, -36)
        painter.setPen(QColor("#475467"))
        painter.drawText(16, 24, self.title)
        values = [value for _, value in self.series if value is not None]
        if not values:
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "本月暂无实测记录")
            return
        high = max(values) or 1
        low = min(0, min(values))
        span = max(1, high - low)
        painter.setPen(QPen(QColor("#e4e7ec"), 1))
        for step in range(5):
            y = area.top() + area.height() * step / 4
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            label = f"{high - span * step / 4:,.0f}"
            painter.drawText(QRectF(0, y - 9, 45, 18), Qt.AlignmentFlag.AlignRight, label)
        points = []
        for index, (_, value) in enumerate(self.series):
            if value is None:
                points.append(None)
                continue
            x = area.left() + area.width() * index / max(1, len(self.series) - 1)
            y = area.bottom() - area.height() * (value - low) / span
            points.append(QPointF(x, y))
        painter.setPen(QPen(QColor("#3366cc"), 2))
        path = QPainterPath()
        open_path = False
        for point in points:
            if point is None:
                open_path = False
            elif not open_path:
                path.moveTo(point)
                open_path = True
            else:
                path.lineTo(point)
        painter.drawPath(path)
        for index in {0, len(self.series) // 2, len(self.series) - 1}:
            if 0 <= index < len(self.series):
                x = area.left() + area.width() * index / max(1, len(self.series) - 1)
                painter.drawText(
                    QRectF(x - 24, area.bottom() + 8, 48, 20),
                    Qt.AlignmentFlag.AlignCenter,
                    self.series[index][0][-2:],
                )
        if self.selected_date:
            index = next((i for i, (day, _) in enumerate(self.series) if day == self.selected_date), None)
            if index is not None and points[index] is not None:
                painter.setBrush(QColor("#ffffff"))
                painter.setPen(QPen(QColor("#234b9a"), 2))
                painter.drawEllipse(points[index], 5, 5)
