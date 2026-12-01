"""Clean Flowing Memory Panel with modal Shared Pool import and seamless 1-click grant confirmation."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from memory_flow import MemoryFlow
import pool_import


class MemoryCleanPanel(QWidget):
    """Calm, uncluttered memory view: search + 3 stage tabs + modal Shared Pool import."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self.current_stage: str | None = "active"
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(14)

        # Top bar: stage segments + search + "Import from Pool" button
        top = QHBoxLayout()
        self.stage_btns: dict[str | None, QPushButton] = {}
        for key, label in (("active", "有效记忆"), ("candidate", "待确认"), ("discarded", "30天回收区"), (None, "全部")):
            b = QPushButton(label)
            b.setObjectName("SegBtn")
            b.clicked.connect(lambda _c=False, k=key: self._set_stage(k))
            top.addWidget(b)
            self.stage_btns[key] = b

        top.addSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索记忆…")
        self.search_edit.returnPressed.connect(self.refresh_all)
        top.addWidget(self.search_edit, 1)

        pool_btn = QPushButton("从共享池导入…")
        pool_btn.clicked.connect(self._open_pool_dialog)
        top.addWidget(pool_btn)
        lay.addLayout(top)

        # Clean list card
        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(14, 14, 14, 14)
        c_lay.setSpacing(10)

        self.mem_list = QListWidget()
        c_lay.addWidget(self.mem_list, 1)

        # Quick add & actions row
        foot = QHBoxLayout()
        self.kind_cb = QComboBox()
        self.kind_cb.addItems(["事实 (fact)", "经验 (lesson)", "约定 (agreement)", "决策 (decision)"])
        self.new_edit = QLineEdit()
        self.new_edit.setPlaceholderText("记一条新事实或约定…")
        self.new_edit.returnPressed.connect(self._add_entry)
        add_btn = QPushButton("记录")
        add_btn.setObjectName("PrimaryBtn")
        add_btn.clicked.connect(self._add_entry)
        confirm_btn = QPushButton("确认生效")
        confirm_btn.clicked.connect(lambda: self._act("confirm"))
        pin_btn = QPushButton("常驻钉住")
        pin_btn.clicked.connect(lambda: self._act("pin"))
        restore_btn = QPushButton("恢复")
        restore_btn.clicked.connect(lambda: self._act("restore"))

        foot.addWidget(self.kind_cb)
        foot.addWidget(self.new_edit, 1)
        foot.addWidget(add_btn)
        foot.addWidget(confirm_btn)
        foot.addWidget(pin_btn)
        foot.addWidget(restore_btn)
        c_lay.addLayout(foot)

        lay.addWidget(card, 1)
        self._set_stage("active")

    def _set_stage(self, stage: str | None) -> None:
        self.current_stage = stage
        for k, btn in self.stage_btns.items():
            btn.setProperty("active", "true" if k == stage else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.refresh_all()

    def _selected_kind(self) -> str:
        t = self.kind_cb.currentText()
        for k in ("fact", "lesson", "agreement", "decision"):
            if k in t:
                return k
        return "fact"

    def refresh_all(self) -> None:
        self.mem_list.clear()
        try:
            mf = MemoryFlow(self.project_getter())
            res = mf.query(stage=self.current_stage, q=self.search_edit.text().strip(), limit=100)
            for e in res["entries"]:
                pin = "📌 " if e.get("pinned") else ""
                kind_cn = {"fact": "事实", "lesson": "经验", "agreement": "约定", "decision": "决策", "risk": "风险"}.get(e["kind"], e["kind"])
                li = QListWidgetItem(f"{pin}[{kind_cn}]  {e.get('text', '')}")
                li.setData(Qt.ItemDataRole.UserRole, e)
                self.mem_list.addItem(li)
            if self.mem_list.count() == 0:
                self.mem_list.addItem("这里很干净，暂时没有这一类的记忆条目。")
        except Exception as exc:
            self.mem_list.addItem(f"读取失败：{exc}")

    def _add_entry(self) -> None:
        txt = self.new_edit.text().strip()
        if not txt:
            return
        try:
            mf = MemoryFlow(self.project_getter())
            kind = self._selected_kind()
            ev = mf.append_event("user", "propose", kind, {"text": txt})
            if kind in ("fact", "lesson"):
                mf.append_event("user", "confirm", kind, entry_id=ev["entry_id"])
            self.new_edit.clear()
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "记录失败", str(exc))

    def _act(self, action: str) -> None:
        cur = self.mem_list.currentItem()
        if not cur:
            return
        e = cur.data(Qt.ItemDataRole.UserRole)
        if not isinstance(e, dict):
            return
        try:
            mf = MemoryFlow(self.project_getter())
            grant_tok = None
            if e["kind"] in ("agreement", "decision", "preference") and action in ("confirm", "restore"):
                ans = QMessageBox.question(
                    self,
                    "单次授权确认",
                    f"「{e.get('text', '')[:40]}」属于约定/决策类。\n是否授予本次单次修改权限（用完即失效）？",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
                grant_tok = mf.issue_grant("any", ttl_seconds=60)["token"]
            mf.append_event("user", action, e["kind"], entry_id=e["id"], grant_token=grant_tok)
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "操作提示", str(exc))

    def _open_pool_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("从共享池选择导入（默认隔离，导入为复制）")
        dlg.resize(480, 380)
        d_lay = QVBoxLayout(dlg)
        d_lay.setContentsMargins(16, 16, 16, 16)
        d_lay.setSpacing(10)

        hint = QLabel("共享池默认与当前项目隔离。勾选需要的条目后，将复制一份进入本项目记忆：")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        d_lay.addWidget(hint)

        pool_dir = Path(self.project_getter()) / ".workbench-pool-demo"
        if not pool_dir.exists():
            (pool_dir / "通用协作约定").mkdir(parents=True, exist_ok=True)
            (pool_dir / "通用协作约定" / "independent-review.json").write_text(
                json.dumps({"kind": "agreement", "title": "执行报告不等于验收", "body": "必须经独立主脑核对真实差异与测试。"}, ensure_ascii=False),
                encoding="utf-8",
            )

        tree_w = QTreeWidget()
        tree_w.setHeaderLabels(["共享池文件夹与条目"])
        tree = pool_import.scan_pool_tree(pool_dir)

        def _add(parent_item, node):
            it = QTreeWidgetItem([node["name"]])
            it.setData(0, Qt.ItemDataRole.UserRole, node)
            if "children" not in node:
                it.setCheckState(0, Qt.CheckState.Unchecked)
            if parent_item is None:
                tree_w.addTopLevelItem(it)
            else:
                parent_item.addChild(it)
            for c in node.get("children", []):
                _add(it, c)
            it.setExpanded(True)

        _add(None, tree)
        d_lay.addWidget(tree_w, 1)

        btns = QHBoxLayout()
        cancel_b = QPushButton("取消")
        cancel_b.clicked.connect(dlg.reject)
        ok_b = QPushButton("复制导入所选")
        ok_b.setObjectName("PrimaryBtn")

        def _do_import():
            paths = []

            def _walk(item: QTreeWidgetItem):
                n = item.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(n, dict) and "children" not in n and item.checkState(0) == Qt.CheckState.Checked:
                    paths.append(n["path"])
                for i in range(item.childCount()):
                    _walk(item.child(i))

            for i in range(tree_w.topLevelItemCount()):
                _walk(tree_w.topLevelItem(i))
            if not paths:
                return
            mf = MemoryFlow(self.project_getter())
            res = pool_import.import_to_project(pool_dir, paths, mf, actor="user")
            QMessageBox.information(dlg, "已导入", f"已复制导入 {res['count']} 条到当前项目。")
            dlg.accept()
            self.refresh_all()

        ok_b.clicked.connect(_do_import)
        btns.addStretch()
        btns.addWidget(cancel_b)
        btns.addWidget(ok_b)
        d_lay.addLayout(btns)
        dlg.exec()
