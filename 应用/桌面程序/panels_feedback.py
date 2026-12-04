"""Native PySide6 Feedback Inbox Panel (migrated 20 legacy items + full closure workflow)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from feedback_inbox import STATES, FeedbackInbox

STATE_LABELS: dict[str, str] = {
    "new": "待分拣",
    "triaged": "已分拣",
    "in_progress": "处理中",
    "resolved": "已解决",
    "closed": "已关闭",
}


def _state_label(state: str) -> str:
    return STATE_LABELS.get(state, state)


class FeedbackPanel(QWidget):
    """View, submit, triage, and close workbench feedback items."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: Filter + List
        left = QWidget()
        l_lay = QVBoxLayout(left)
        l_lay.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.filter_cb = QComboBox()
        self.filter_cb.addItem("全部", None)
        for st in STATES:
            self.filter_cb.addItem(_state_label(st), st)
        self.filter_cb.currentTextChanged.connect(self.refresh_all)
        ref_btn = QPushButton("刷新")
        ref_btn.clicked.connect(self.refresh_all)
        top.addWidget(QLabel("状态筛选:"))
        top.addWidget(self.filter_cb, 1)
        top.addWidget(ref_btn)
        l_lay.addLayout(top)

        self.list_widget = QListWidget()
        self.list_widget.itemClicked.connect(self._on_selected)
        l_lay.addWidget(self.list_widget, 1)
        splitter.addWidget(left)

        # Right: Detail & State Transition + Submit New
        right = QWidget()
        r_lay = QVBoxLayout(right)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(10)

        det_box = QGroupBox("反馈详情与结案流转（解决/关闭需填写验证结论）")
        d_lay = QVBoxLayout(det_box)
        self.detail_view = QPlainTextEdit()
        self.detail_view.setReadOnly(True)
        d_lay.addWidget(self.detail_view, 1)

        act_row = QHBoxLayout()
        self.state_cb = QComboBox()
        for st in STATES:
            self.state_cb.addItem(_state_label(st), st)
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("填写处理备注或结案验证依据…")
        upd_btn = QPushButton("更新状态")
        upd_btn.setObjectName("PrimaryBtn")
        upd_btn.clicked.connect(self._update_selected)
        act_row.addWidget(self.state_cb)
        act_row.addWidget(self.note_edit, 1)
        act_row.addWidget(upd_btn)
        d_lay.addLayout(act_row)
        r_lay.addWidget(det_box, 2)

        new_box = QGroupBox("新增反馈")
        n_lay = QVBoxLayout(new_box)
        self.new_title = QLineEdit()
        self.new_title.setPlaceholderText("标题（最多 120 字符）")
        self.new_detail = QPlainTextEdit()
        self.new_detail.setPlaceholderText("问题描述、操作步骤与预期结果…")
        self.new_detail.setMaximumHeight(90)
        add_btn = QPushButton("提交到本机收件箱")
        add_btn.clicked.connect(self._submit_new)
        n_lay.addWidget(self.new_title)
        n_lay.addWidget(self.new_detail)
        n_lay.addWidget(add_btn, alignment=Qt.AlignmentFlag.AlignRight)
        r_lay.addWidget(new_box, 1)

        splitter.addWidget(right)
        splitter.setSizes([380, 660])
        lay.addWidget(splitter, 1)

    def refresh_all(self) -> None:
        self.list_widget.clear()
        st = self.filter_cb.currentData()
        try:
            inbox = FeedbackInbox(self.project_getter())
            items = inbox.list_items(st)
            for row in items:
                st_val = row.get("state", "")
                li = QListWidgetItem(f"[{_state_label(st_val)}] {row['title']}")
                li.setData(Qt.ItemDataRole.UserRole, row)
                self.list_widget.addItem(li)
        except Exception as exc:
            self.list_widget.addItem(f"读取反馈失败：{exc}")

    def _on_selected(self, item: QListWidgetItem) -> None:
        row = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        st_val = row.get("state", "new")
        idx = self.state_cb.findData(st_val)
        if idx >= 0:
            self.state_cb.setCurrentIndex(idx)
        else:
            self.state_cb.setCurrentText(_state_label(st_val))
        self.note_edit.setText(row.get("note", ""))
        self.detail_view.setPlainText(
            f"ID: {row['id']}\n标题: {row['title']}\n来源: {row['source']}\n"
            f"状态: {_state_label(st_val)} ({st_val})\n创建: {row['created']} | 更新: {row['updated']}\n"
            f"结案备注: {row.get('note') or '（无）'}\n\n--- 详情 ---\n{row['detail']}"
        )

    def _update_selected(self) -> None:
        cur = self.list_widget.currentItem()
        if not cur:
            return
        row = cur.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        target_state = self.state_cb.currentData() or self.state_cb.currentText()
        if target_state in ("resolved", "closed") and not self.note_edit.text().strip():
            QMessageBox.information(
                self,
                "需要填写验证依据",
                "将反馈流转为「已解决」或「已关闭」前，请先填写结案验证依据或处理结论。",
            )
            self.note_edit.setFocus()
            return
        try:
            inbox = FeedbackInbox(self.project_getter())
            inbox.update_state(row["id"], target_state, self.note_edit.text())
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "状态更新拒绝", str(exc))

    def _submit_new(self) -> None:
        try:
            inbox = FeedbackInbox(self.project_getter())
            inbox.submit(self.new_title.text(), self.new_detail.toPlainText(), source="desktop-v2")
            self.new_title.clear()
            self.new_detail.clear()
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "提交失败", str(exc))
