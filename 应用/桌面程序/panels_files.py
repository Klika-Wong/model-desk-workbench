"""Clean VS Code-style Files & Red/Green Diff Panel with collapsible 1-line rules bar."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QThread, Signal, Qt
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

import env_resolver
from memory_flow import MemoryFlow
from styles import DiffHighlighter
import workspace_tree


class WorkspaceScanJob(QThread):
    completed = Signal(object, object)

    def __init__(self, project, changed_only, parent=None):
        super().__init__(parent)
        self.project, self.changed_only = project, changed_only

    def run(self):
        try:
            self.completed.emit(workspace_tree.scan_workspace_tree(self.project, max_depth=4), None)
        except Exception as exc:
            self.completed.emit(None, str(exc))


class FilesAndRulesPanel(QWidget):
    """Uncluttered file explorer + red/green Diff/Source viewer; rules stay tucked in a slim bar."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self._last_rules: dict = {}
        self._scan_job = None
        self._settings = QSettings("PersonalWorkbench", "DesktopV5")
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
        self.grant_rules_btn = QPushButton("单次授权修改规则…")
        self.grant_rules_btn.clicked.connect(self._request_rules_grant)
        self.only_changed_cb = QCheckBox("仅看改动")
        self.only_changed_cb.toggled.connect(self.refresh_tree)
        ref_btn = QPushButton("刷新")
        ref_btn.clicked.connect(self.refresh_tree)
        top.addWidget(self.summary_lbl, 1)
        top.addWidget(self.rules_btn)
        top.addWidget(self.grant_rules_btn)
        top.addWidget(self.only_changed_cb)
        top.addWidget(ref_btn)
        lay.addLayout(top)

        # Slim rules & environment inheritance banner above splitter
        banner = QFrame()
        banner.setObjectName("Card")
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(12, 6, 12, 6)
        self.rules_banner_lbl = QLabel("正在加载目录规则与环境策略…")
        self.rules_banner_lbl.setObjectName("Muted")
        self.rules_banner_lbl.setWordWrap(True)
        b_lay.addWidget(self.rules_banner_lbl, 1)
        lay.addWidget(banner)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["文件", "改动"])
        self.tree.setColumnWidth(0, 230)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.splitter.addWidget(self.tree)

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

        self.splitter.addWidget(viewer_card)
        self._restore_splitter_sizes()
        self.splitter.splitterMoved.connect(self._save_splitter_sizes)
        lay.addWidget(self.splitter, 1)
        self._update_rules_banner()

    def _restore_splitter_sizes(self) -> None:
        raw = self._settings.value("files_panel/splitter_sizes")
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            try:
                sizes = [int(raw[0]), int(raw[1])]
                if all(s > 0 for s in sizes):
                    self.splitter.setSizes(sizes)
                    return
            except (TypeError, ValueError):
                pass
        self.splitter.setSizes([300, 740])

    def _save_splitter_sizes(self, *_args) -> None:
        if self.splitter.orientation() == Qt.Orientation.Horizontal:
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sum(sizes) > 0:
                self._settings.setValue("files_panel/splitter_sizes", sizes)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        target = (
            Qt.Orientation.Vertical
            if self.width() < 900
            else Qt.Orientation.Horizontal
        )
        if self.splitter.orientation() != target:
            self.splitter.setOrientation(target)
            if target == Qt.Orientation.Horizontal:
                self._restore_splitter_sizes()

    def _format_env_strategy(self, proj) -> str:
        try:
            info = env_resolver.resolve_environment(proj, "")
        except Exception as exc:
            return f"环境策略：0MB 常驻（解析回退: {exc}）"
        if isinstance(info, dict):
            strategy = (
                info.get("strategy")
                or info.get("mode")
                or info.get("label")
                or info.get("resolution")
            )
            detail = info.get("path") or info.get("env_path") or info.get("source") or ""
            if strategy:
                return f"环境策略：{strategy}" + (f"（{detail}）" if detail else "")
            if info.get("reused") or info.get("reuse"):
                return "环境策略：就近复用" + (f"（{detail}）" if detail else "")
            return "环境策略：0MB 常驻 / 就近复用" + (f"（{detail}）" if detail else "")
        if info:
            return f"环境策略：{info}"
        return "环境策略：0MB 常驻 / 就近复用"

    def _update_rules_banner(self) -> None:
        vals = self._last_rules.get("values") or {}
        srcs = self._last_rules.get("sources") or {}
        directory = self._last_rules.get("directory", ".")
        retention = f"retention_days={vals.get('retention_days', 30)}({srcs.get('retention_days', '默认')})"
        vc = f"version_control={vals.get('version_control', 'git')}({srcs.get('version_control', '默认')})"
        pool_val = "开启" if vals.get("pool_isolation", True) else "关闭"
        pool = f"pool_isolation={pool_val}({srcs.get('pool_isolation', '默认')})"
        agents_list = ", ".join(vals.get("allowed_agents") or []) or "默认"
        agents = f"allowed_agents={agents_list}({srcs.get('allowed_agents', '默认')})"
        env_str = self._format_env_strategy(self.project_getter())
        self.rules_banner_lbl.setText(
            f"规则[{directory}]：{retention} · {vc} · {pool} · {agents}  |  {env_str}"
        )

    def refresh_tree(self) -> None:
        proj = self.project_getter()
        if self._scan_job and self._scan_job.isRunning():
            self.summary_lbl.setText("正在读取，完成后自动刷新…")
            return
        job = WorkspaceScanJob(proj, self.only_changed_cb.isChecked(), self)
        self._scan_job = job
        job.completed.connect(lambda data, error, worker=job, root=proj:
                              self._scan_finished(worker, root, data, error))
        job.finished.connect(job.deleteLater)
        job.start()

    def _scan_finished(self, job, project, data, error) -> None:
        if self._scan_job is job:
            self._scan_job = None
        if str(Path(project).resolve()) != str(Path(self.project_getter()).resolve()):
            self.refresh_tree()
            return
        if error:
            self.tree.clear()
            self.summary_lbl.setText(f"读取失败：{error}")
            return
        self.tree.clear()

        changed = data["tree"].get("changed_count", 0)
        self.summary_lbl.setText(f"当前目录共有 {changed} 个改动文件")
        self._last_rules = data["tree"].get("rules") or {}
        self._update_rules_banner()
        only_changed = job.changed_only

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
            f"• 允许执行端：{', '.join(vals.get('allowed_agents') or [])}（来源：{srcs.get('allowed_agents', '默认')}）\n\n"
            "子目录默认沿用上级规则，可在该目录 .workbench/rules.md 中覆盖。"
        )
        QMessageBox.information(self, "目录规则与继承来源", msg)

    def _request_rules_grant(self) -> None:
        reply = QMessageBox.question(
            self,
            "单次授权修改规则",
            "确认申请 60 秒单次设置修改授权（settings grant）？\n"
            "授权生效后可在 60 秒内修改当前目录的 .workbench/rules.md。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            proj = self.project_getter()
            grant = MemoryFlow(proj).issue_grant("settings", ttl_seconds=60)
            grant_id = (
                grant.get("grant_id") or grant.get("id") or "settings"
                if isinstance(grant, dict)
                else str(grant)
            )
            QMessageBox.information(
                self,
                "授权已签发",
                f"已签发 60 秒单次设置修改授权。\n授权标识：{grant_id}",
            )
        except Exception as exc:
            QMessageBox.warning(self, "授权失败", str(exc))

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        node = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(node, dict):
            return
        if node.get("kind") == "directory":
            self._last_rules = node.get("rules") or self._last_rules
            self._update_rules_banner()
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
        self._update_rules_banner()
        self.file_title.setText(rel)
        self.source_edit.setPlainText(data.get("content") or "")
        diff_text = data.get("diff") or ""
        if diff_text.strip():
            self.diff_edit.setPlainText(diff_text)
            self.tabs.setCurrentIndex(0)
        else:
            self.diff_edit.setPlainText("该文件目前没有未提交的修改。")
            self.tabs.setCurrentIndex(1)
