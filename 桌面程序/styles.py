"""Codex-inspired clean light workspace + graphite sidebar QSS theme and light Diff highlighter."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat

CLEAN_LIGHT_QSS = """
QMainWindow, QWidget {
    background-color: #f8f9fb;
    color: #20242b;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 14px;
}

/* Graphite Sidebar (#202123) */
QFrame#SideBar {
    background-color: #202123;
    border-right: 1px solid #161719;
}
QFrame#SideBar QLabel {
    background: transparent;
    color: #9ca3af;
    font-size: 12px;
    font-weight: 600;
}
QFrame#SideBar QLabel#BrandTitle {
    color: #ffffff;
    font-size: 15px;
    font-weight: 700;
}
QFrame#SideBar QListWidget {
    background-color: transparent;
    border: none;
    color: #ececf1;
    font-size: 13.5px;
    outline: none;
}
QFrame#SideBar QListWidget::item {
    padding: 7px 10px;
    border-radius: 6px;
    margin-bottom: 2px;
}
QFrame#SideBar QListWidget::item:hover {
    background-color: #2c2d31;
}
QFrame#SideBar QListWidget::item:selected {
    background-color: #34363b;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#SideActionBtn {
    background-color: #2c2d31;
    color: #ececf1;
    border: 1px solid #3c3e45;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    min-height: 26px;
}
QPushButton#SideActionBtn:hover {
    background-color: #3a3c42;
}
QPushButton#NavBtn {
    background: transparent;
    color: #d1d5db;
    border: none;
    border-radius: 6px;
    padding: 9px 12px;
    text-align: left;
    font-size: 14px;
    min-height: 36px;
}
QPushButton#NavBtn:hover {
    background-color: #2c2d31;
    color: #ffffff;
}
QPushButton#NavBtn[active="true"] {
    background-color: #34363b;
    color: #ffffff;
    font-weight: 600;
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
QLabel#StatusPill {
    background-color: #eef4ff;
    color: #2952a3;
    border: 1px solid #d0e0ff;
    border-radius: 12px;
    padding: 4px 12px;
    font-size: 12.5px;
    font-weight: 600;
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
QPushButton#CalCell:hover {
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
"""


class DiffHighlighter(QSyntaxHighlighter):
    """Clean light-theme unified diff red/green highlighter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fmt_add = QTextCharFormat()
        self.fmt_add.setForeground(QColor("#166534"))
        self.fmt_add.setBackground(QColor("#dcfce7"))

        self.fmt_del = QTextCharFormat()
        self.fmt_del.setForeground(QColor("#991b1b"))
        self.fmt_del.setBackground(QColor("#fee2e2"))

        self.fmt_hunk = QTextCharFormat()
        self.fmt_hunk.setForeground(QColor("#2952a3"))
        self.fmt_hunk.setBackground(QColor("#eef4ff"))
        self.fmt_hunk.setFontWeight(QFont.Weight.Bold)

        self.fmt_meta = QTextCharFormat()
        self.fmt_meta.setForeground(QColor("#667085"))

    def highlightBlock(self, text: str) -> None:
        if text.startswith("+++") or text.startswith("---"):
            self.setFormat(0, len(text), self.fmt_meta)
        elif text.startswith("@@"):
            self.setFormat(0, len(text), self.fmt_hunk)
        elif text.startswith("+"):
            self.setFormat(0, len(text), self.fmt_add)
        elif text.startswith("-"):
            self.setFormat(0, len(text), self.fmt_del)
