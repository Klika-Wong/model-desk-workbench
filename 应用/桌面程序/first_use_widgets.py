"""Display widgets used by the first-use settings dialog."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout


class ElidedLabel(QLabel):
    def __init__(self, value="", *, middle=False, copy_label="复制完整内容"):
        super().__init__()
        self.mode = Qt.TextElideMode.ElideMiddle if middle else Qt.TextElideMode.ElideRight
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName("Detail")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        action = QAction(copy_label, self)
        action.triggered.connect(lambda: QApplication.clipboard().setText(self.value))
        self.addAction(action)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.set_value(value)

    def set_value(self, value):
        self.value = value
        self.setToolTip(value)
        self.setAccessibleName(value)
        self._fit()

    def _fit(self):
        self.setText(self.fontMetrics().elidedText(self.value, self.mode, self.contentsRect().width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()


def program_card(name, path, registered=False):
    card = QFrame()
    card.setObjectName("ProgramCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 7, 12, 7)
    layout.setSpacing(3)
    heading = QHBoxLayout()
    title = ElidedLabel(name)
    title.setObjectName("ProgramName")
    heading.addWidget(title, 1)
    status = QLabel("手动登记" if registered else ("已发现" if path else "未发现"))
    status.setObjectName("Detail")
    heading.addWidget(status)
    layout.addLayout(heading)
    if path:
        layout.addWidget(ElidedLabel(str(path), middle=True, copy_label="复制完整路径"))
    return card


def settings_style(light, reading_size=13):
    bg, panel, field, line, text, muted, accent, on_accent, note, note_text = (
        ("#f6f7f9", "#ffffff", "#f0f2f5", "#d6dae0", "#20242a", "#52636d",
         "#205dbb", "#ffffff", "#fbefda", "#744b19") if light else
        ("#111315", "#181b1f", "#20242a", "#363c45", "#edf0f4", "#a9b1bd",
         "#82adff", "#101c32", "#342d21", "#efd49f"))
    size_rule = (f"QLabel, QPushButton, QCheckBox, QComboBox, QLineEdit, QListWidget, QPlainTextEdit "
                 f"{{font-size: {reading_size}px;}}" if reading_size != 13 else "")
    return size_rule + f"""
        QDialog, QWidget#SettingsPage, QWidget#ProgramStack {{ background: {bg}; color: {text}; }}
        QScrollArea#ProgramScroll {{ background: {bg}; border: 0; }}
        QListWidget#SettingsNav {{ background: {panel}; border: 0; border-right: 1px solid {line}; padding: 8px; }}
        QListWidget#SettingsNav::item {{ padding: 8px; color: {muted}; }}
        QListWidget#SettingsNav::item:selected {{ background: {field}; color: {accent}; border-left: 2px solid {accent}; }}
        QCheckBox {{ color: {text}; }}
        QLabel {{ background: transparent; color: {text}; border: none; }}
        QLabel#SectionTitle, QLabel#ProgramName {{ font-weight: 600; }}
        QLabel#Detail {{ color: {muted}; }}
        QFrame#ProgramCard {{ background: {panel}; border: 1px solid {line}; border-radius: 7px; }}
        QLabel#Notice {{ background: {note}; color: {note_text}; padding: 5px 8px; border-radius: 4px; }}
        QPushButton {{ background: {panel}; color: {text}; border: 1px solid {line}; border-radius: 5px;
                       padding: 4px 10px; min-height: 1.25em; }}
        QPushButton:hover, QPushButton:focus, QLabel:focus {{ border: 1px solid {accent}; }}
        QPushButton:disabled {{ color: {muted}; }}
        QPushButton#CopySetup {{ background: {accent}; color: {on_accent}; font-weight: 600; }}
        QPushButton#CopySetup:disabled {{ background: {panel}; color: {muted}; }}
        QLineEdit, QListWidget, QPlainTextEdit {{ background: {field}; color: {text}; border: 1px solid {line};
                                                  border-radius: 5px; padding: 4px 7px; }}
    """
