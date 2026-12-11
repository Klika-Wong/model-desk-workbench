"""Translate native dialog labels while preserving editable fields and project paths."""
import json
from functools import lru_cache
from pathlib import Path
from PySide6.QtWidgets import QLabel, QAbstractButton, QComboBox, QListWidget, QWidget, QPlainTextEdit
from PySide6.QtGui import QAction

@lru_cache(maxsize=1)
def english():
    path = Path(__file__).resolve().parents[1] / "文档" / "界面英文.json"
    return json.loads(path.read_text(encoding="utf8"))

def translate_widgets(root, language):
    phrases = english() if language == "en" else {}
    def apply(obj, attr, getter, setter):
        current = getter()
        if not current:
            return
        original = obj.property("_wb_original_" + attr)
        if original is None or obj.property("_wb_display_" + attr) != current:
            original = current
            obj.setProperty("_wb_original_" + attr, current)
        result = phrases.get(original, original)
        obj.setProperty("_wb_display_" + attr, result)
        if result != current:
            setter(result)
    apply(root, "title", root.windowTitle, root.setWindowTitle)
    for label in root.findChildren(QLabel):
        if label.__class__ is QLabel:
            apply(label, "text", label.text, label.setText)
    for button in root.findChildren(QAbstractButton):
        apply(button, "text", button.text, button.setText)
    for widget in root.findChildren(QWidget):
        apply(widget, "a11y", widget.accessibleName, widget.setAccessibleName)
    for field in root.findChildren(QPlainTextEdit):
        apply(field, "placeholder", field.placeholderText, field.setPlaceholderText)
    for action in root.findChildren(QAction):
        apply(action, "text", action.text, action.setText)
    nav = root.findChild(QListWidget, "SettingsNav")
    if nav is not None:
        for i in range(nav.count()):
            item = nav.item(i)
            apply(nav, "nav" + str(i), item.text, item.setText)
    for combo in root.findChildren(QComboBox):
        for i in range(combo.count()):
            if combo.itemData(i) in ("", 13):
                apply(combo, "option" + str(i), lambda: combo.itemText(i), lambda s: combo.setItemText(i, s))

