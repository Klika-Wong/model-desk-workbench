"""Clean VS Code-style Files & Red/Green Diff Panel with collapsible 1-line rules bar."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from styles import DiffHighlighter
import workspace_tree


class FilesAndRulesPanel(QWidget):
    """Uncluttered file explorer + red/green Diff/Source viewer; rules stay tucked in a slim bar."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self._last_rules: dict = {}
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        # Compact single-line toolbar + rules summary pill
        top = QHBoxLayout()
        self.summary_lbl = QLabel("正在读取文件…")
        self.summary_lbl.setObjectName("Muted")
        self.rules_btn = QPushButton("查看当前目录规则")
        self.rules_btn.clicked.connect(self._show_rules_dialog)
        self.only_changed_cb = QCheckBox("仅看改动")
        self.only_changed_cb.toggled.connect(self.refresh_tree)
        ref_btn = QPushButton("刷新")
        ref_btn.clicked.connect(self.refresh_tree)
        top.addWidget(self.summary_lbl, 1)
        top.addWidget(self.rules_btn)
        top.addWidget(self.only_changed_cb)
        top.addWidget(ref_btn)
        lay.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["文件", "改动"])
        self.tree.setColumnWidth(0, 230)
        self.tree.itemClicked.connect(self._on_item_clicked)
        splitter.addWidget(self.tree)

        viewer_card = QFrame()
        viewer_card.setObjectName("Card")
        v_lay = QVBoxLayout(viewer_card)
        v_lay.setContentsMargins(12, 12, 12, 12)
        v_lay.setSpacing(8)

        self.file_title = QLabel("在左侧选择文件查看内容或改动对比")
        self.file_title.setObjectName("CardTitle")
        v_lay.addWidget(self.file_title)

        self.tabs = QTabWidget()
        mono = QFont("Consolas", 10)
        self.diff_edit = QPlainTextEdit()
        self.diff_edit.setReadOnly(True)
        self.diff_edit.setFont(mono)
        self._hl = DiffHighlighter(self.diff_edit.document())

        self.source_edit = QPlainTextEdit()
        self.source_edit.setReadOnly(True)
        self.source_edit.setFont(mono)

        self.tabs.addTab(self.diff_edit, "修改对比")
        self.tabs.addTab(self.source_edit, "文件内容")
        v_lay.addWidget(self.tabs, 1)

        splitter.addWidget(viewer_card)
        splitter.setSizes([300, 740])
        lay.addWidget(splitter, 1)

    def refresh_tree(self) -> None:
        proj = self.project_getter()
        self.tree.clear()
        try:
            data = workspace_tree.scan_workspace_tree(proj, max_depth=4)
        except Exception as exc:
            self.summary_lbl.setText(f"读取失败：{exc}")
            return

        changed = data["tree"].get("changed_count", 0)
        self.summary_lbl.setText(f"当前目录共有 {changed} 个改动文件")
        self._last_rules = data["tree"].get("rules") or {}
        only_changed = self.only_changed_cb.isChecked()

        def _populate(parent_item, node: dict) -> None:
            if only_changed:
                if node["kind"] == "directory" and node["path"] != "." and not node.get("changed_count"):
                    return
                if node["kind"] == "file" and not node.get("status"):
                    return
            if node["kind"] == "directory":
                badge = f"{node['changed_count']}" if node.get("changed_count") else ""
                label = f"📁 {node['name']}"
            else:
                badge = node.get("status") or ""
                label = f"📄 {node['name']}"

            item = QTreeWidgetItem([label, badge])
            item.setData(0, Qt.ItemDataRole.UserRole, node)
            if parent_item is None:
                self.tree.addTopLevelItem(item)
            else:
                parent_item.addChild(item)
            if node["kind"] == "directory":
                for c in node.get("children", []):
                    _populate(item, c)
                if node.get("level", 0) <= 1:
                    item.setExpanded(True)

        _populate(None, data["tree"])

    def _show_rules_dialog(self) -> None:
        vals = self._last_rules.get("values") or {}
        srcs = self._last_rules.get("sources") or {}
        msg = (
            f"目录：{self._last_rules.get('directory', '.')}\n\n"
            f"• 记忆保留天数：{vals.get('retention_days', 30)} 天（来源：{srcs.get('retention_days', '默认')}）\n"
            f"• 版本管理方式：{vals.get('version_control', 'git')}（来源：{srcs.get('version_control', '默认')}）\n"
            f"• 共享池隔离：{'开启' if vals.get('pool_isolation', True) else '关闭'}（来源：{srcs.get('pool_isolation', '默认')}）\n"
            f"• 允许执行端：{', '.join(vals.get('allowed_agents') or [])}\n\n"
            "子目录默认沿用上级规则，可在该目录 .workbench/rules.md 中覆盖。"
        )
        QMessageBox.information(self, "目录规则与继承来源", msg)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        node = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(node, dict):
            return
        if node.get("kind") == "directory":
            self._last_rules = node.get("rules") or self._last_rules
            return
        rel = node.get("path")
        if not rel:
            return
        try:
            data = workspace_tree.read_workspace_file(self.project_getter(), rel)
        except Exception as exc:
            QMessageBox.warning(self, "无法打开文件", str(exc))
            return
        self._last_rules = data.get("rules") or self._last_rules
        self.file_title.setText(rel)
        self.source_edit.setPlainText(data.get("content") or "")
        diff_text = data.get("diff") or ""
        if diff_text.strip():
            self.diff_edit.setPlainText(diff_text)
            self.tabs.setCurrentIndex(0)
        else:
            self.diff_edit.setPlainText("该文件目前没有未提交的修改。")
            self.tabs.setCurrentIndex(1)
