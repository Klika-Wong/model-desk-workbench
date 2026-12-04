"""Clean Codex-style Tasks & Live Execution Panel (low-frequency controls tucked into a dialog)."""
from __future__ import annotations

import json
from uuid import uuid4

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QInputDialog,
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

from dispatch_policy import evaluate_dispatch
import executor_bridge
from model_cards import ModelCardsStore
import model_strength_switch as mss
from project_connector import Exchange
import single_run
import worktree_runner


class SingleRunJob(QThread):
    """Run one :class:`single_run.SingleRunSession` off the UI thread."""

    completed = Signal(object)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session

    def run(self) -> None:
        try:
            result = self.session.run()
        except BaseException as exc:
            result = {
                "allowed": True, "started": False, "ok": False,
                "reason": f"{type(exc).__name__}: {exc}",
                "error": str(exc), "output": "",
                "project_root": str(self.session.project_root),
                "task_id": None, "call_id": None,
                "logical_call_id": self.session.logical_call_id,
                "attempt": self.session.attempt,
                "outcome": "failed", "task_state": None,
                "submitted": False, "accepted": False,
                "cancelled": False,
                "requested_config": None, "applied_config": None,
                "usage": {}, "observations": [], "ledger_result": None,
                "duration_ms": None,
            }
        self.completed.emit(result)


class AdvancedControlDialog(QDialog):
    """Dual-brain lease controls plus Git worktree isolation, all in one dialog."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self._leases: list[dict] = []
        self.setWindowTitle("双主脑分配与并行分支管理")
        self.setObjectName("advanced_control_dialog")
        self.resize(900, 680)
        self._build_ui()
        self.refresh()

    # ---------- layout ----------
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(14)

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addWidget(QLabel("当前项目双主脑租约与分歧："))
        self.lease_list = QListWidget()
        self.lease_list.setObjectName("lease_list")
        self.lease_list.setMinimumHeight(110)
        self.lease_list.currentItemChanged.connect(self._on_lease_selected)
        left.addWidget(self.lease_list, 1)

        assign_box = QFrame()
        assign_box.setObjectName("Card")
        a_lay = QVBoxLayout(assign_box)
        a_lay.setContentsMargins(10, 10, 10, 10)
        a_lay.setSpacing(6)
        a_lay.addWidget(QLabel("分配主脑 A（复审主脑 B 可选）："))
        self.task_edit = QLineEdit()
        self.task_edit.setObjectName("advanced_task_id")
        self.task_edit.setPlaceholderText("任务 ID")
        a_lay.addWidget(self.task_edit)

        self.a_id = QLineEdit("brain-antigravity")
        self.a_host = QLineEdit("antigravity")
        self.a_model = QLineEdit("Gemini 4 Carbon")
        self.a_effort = QLineEdit("medium")
        a_lay.addLayout(self._brain_row("主脑 A", self.a_id, self.a_host, self.a_model, self.a_effort, "a"))

        self.b_id = QLineEdit()
        self.b_host = QLineEdit("codex")
        self.b_model = QLineEdit("gpt-6-astra")
        self.b_effort = QLineEdit("high")
        self.b_id.setPlaceholderText("留空 = 单主脑")
        a_lay.addLayout(self._brain_row("复审 B", self.b_id, self.b_host, self.b_model, self.b_effort, "b"))

        assign_btn = QPushButton("分配主脑")
        assign_btn.setObjectName("assign_brains_btn")
        assign_btn.clicked.connect(self._assign_brains)
        a_lay.addWidget(assign_btn, alignment=Qt.AlignmentFlag.AlignRight)
        left.addWidget(assign_box)

        verdict_box = QFrame()
        verdict_box.setObjectName("Card")
        v_lay = QVBoxLayout(verdict_box)
        v_lay.setContentsMargins(10, 10, 10, 10)
        v_lay.setSpacing(6)
        v_lay.addWidget(QLabel("录入主脑裁决："))
        v_row = QHBoxLayout()
        self.verdict_brain = QComboBox()
        self.verdict_brain.setObjectName("verdict_brain_id")
        self.verdict_brain.setEditable(True)
        self.verdict_value = QComboBox()
        self.verdict_value.setObjectName("verdict_value")
        self.verdict_value.addItem("通过 (accepted)", "accepted")
        self.verdict_value.addItem("驳回 (blocked)", "blocked")
        v_row.addWidget(self.verdict_brain, 1)
        v_row.addWidget(self.verdict_value, 1)
        v_lay.addLayout(v_row)
        self.verdict_evidence = QPlainTextEdit()
        self.verdict_evidence.setObjectName("verdict_evidence")
        self.verdict_evidence.setPlaceholderText("裁决依据（如独立核对的文件哈希 / 测试输出）")
        self.verdict_evidence.setMaximumHeight(64)
        v_lay.addWidget(self.verdict_evidence)
        record_btn = QPushButton("录入裁决")
        record_btn.setObjectName("record_verdict_btn")
        record_btn.clicked.connect(self._record_verdict)
        v_lay.addWidget(record_btn, alignment=Qt.AlignmentFlag.AlignRight)

        self.user_note = QLineEdit()
        self.user_note.setObjectName("user_verdict_note")
        self.user_note.setPlaceholderText("用户裁决说明（可选）")
        v_lay.addWidget(self.user_note)
        u_row = QHBoxLayout()
        self.approve_btn = QPushButton("用户通过")
        self.approve_btn.setObjectName("approve_user_verdict_btn")
        self.approve_btn.clicked.connect(lambda: self._resolve_user_verdict("accepted"))
        self.reject_btn = QPushButton("驳回裁决")
        self.reject_btn.setObjectName("reject_user_verdict_btn")
        self.reject_btn.clicked.connect(lambda: self._resolve_user_verdict("blocked"))
        for btn in (self.approve_btn, self.reject_btn):
            btn.setEnabled(False)
            u_row.addWidget(btn)
        v_lay.addLayout(u_row)
        left.addWidget(verdict_box)

        self.status_label = QLabel("")
        self.status_label.setObjectName("advanced_status")
        self.status_label.setWordWrap(True)
        left.addWidget(self.status_label)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(QLabel("并行隔离分支（Git Worktree）："))
        self.worktree_list = QListWidget()
        self.worktree_list.setObjectName("worktree_list")
        self.worktree_list.setMinimumHeight(120)
        right.addWidget(self.worktree_list, 1)

        wt_row = QHBoxLayout()
        self.wt_task_edit = QLineEdit()
        self.wt_task_edit.setObjectName("worktree_task_id")
        self.wt_task_edit.setPlaceholderText("任务 ID（字母/数字/_/-）")
        wt_row.addWidget(self.wt_task_edit, 1)
        create_btn = QPushButton("创建隔离分支")
        create_btn.setObjectName("create_worktree_btn")
        create_btn.clicked.connect(self._create_worktree)
        wt_row.addWidget(create_btn)
        right.addLayout(wt_row)

        wt_actions = QHBoxLayout()
        diff_btn = QPushButton("查看选中分支 Diff")
        diff_btn.setObjectName("diff_worktree_btn")
        diff_btn.clicked.connect(self._diff_worktree)
        merge_btn = QPushButton("合并选中分支")
        merge_btn.setObjectName("merge_worktree_btn")
        merge_btn.clicked.connect(self._merge_worktree)
        discard_btn = QPushButton("放弃并清理")
        discard_btn.setObjectName("discard_worktree_btn")
        discard_btn.clicked.connect(self._discard_worktree)
        wt_actions.addWidget(diff_btn)
        wt_actions.addWidget(merge_btn)
        wt_actions.addWidget(discard_btn)
        right.addLayout(wt_actions)

        self.diff_view = QPlainTextEdit()
        self.diff_view.setObjectName("worktree_diff_view")
        self.diff_view.setReadOnly(True)
        self.diff_view.setFont(QFont("Consolas", 9))
        self.diff_view.setPlaceholderText("选中一个隔离分支后查看 Diff…")
        right.addWidget(self.diff_view, 2)

        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        right.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)

        root.addLayout(left, 1)
        root.addLayout(right, 1)

    @staticmethod
    def _brain_row(title, id_edit, host_edit, model_edit, effort_edit, suffix):
        row = QHBoxLayout()
        row.setSpacing(4)
        label = QLabel(title)
        label.setFixedWidth(46)
        row.addWidget(label)
        for field, placeholder, name in (
            (id_edit, "ID", f"brain_{suffix}_id"),
            (host_edit, "宿主", f"brain_{suffix}_host"),
            (model_edit, "型号", f"brain_{suffix}_model"),
            (effort_edit, "强度", f"brain_{suffix}_effort"),
        ):
            field.setObjectName(name)
            field.setPlaceholderText(placeholder)
            row.addWidget(field, 1)
        return row

    # ---------- shared helpers ----------
    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _current_task_id(self) -> str:
        return self.task_edit.text().strip()

    def _brain(self, id_edit, host_edit, model_edit, effort_edit) -> dict:
        return {
            "id": id_edit.text().strip(),
            "host": host_edit.text().strip(),
            "model": model_edit.text().strip(),
            "effort": effort_edit.text().strip() or "default",
        }

    # ---------- leases / dual brain ----------
    def refresh(self) -> None:
        self._reload_leases()
        self._reload_worktrees()

    def _reload_leases(self) -> None:
        self.lease_list.blockSignals(True)
        self.lease_list.clear()
        self._leases = []
        try:
            self._leases = [ls for ls in executor_bridge.list_leases(self.project_getter()) if isinstance(ls, dict)]
        except Exception as exc:
            self._set_status(f"读取双主脑租约失败：{exc}")
        for ls in self._leases:
            pa = (ls.get("primary_brain") or {}).get("id", "-")
            rb = (ls.get("reviewer_brain") or {}).get("id", "-")
            item = QListWidgetItem(
                f"{str(ls.get('task_id', ''))[:14]} · {ls.get('mode')} · "
                f"{ls.get('status')} (A:{pa} / B:{rb})"
            )
            item.setData(Qt.ItemDataRole.UserRole, ls)
            self.lease_list.addItem(item)
        if self.lease_list.count() == 0:
            empty = QListWidgetItem("暂无双主脑分配记录")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.lease_list.addItem(empty)
        self.lease_list.blockSignals(False)
        if self._leases:
            self._select_lease(self._leases[0]["task_id"])
        else:
            self._sync_user_buttons(None)

    def _select_lease(self, task_id: str) -> None:
        for row in range(self.lease_list.count()):
            item = self.lease_list.item(row)
            data = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(data, dict) and data.get("task_id") == task_id:
                self.lease_list.setCurrentItem(item)
                return

    def _on_lease_selected(self, current, _previous=None) -> None:
        data = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        if not isinstance(data, dict):
            self._sync_user_buttons(None)
            return
        self.task_edit.setText(str(data.get("task_id") or ""))
        self.verdict_brain.clear()
        for brain in (data.get("primary_brain"), data.get("reviewer_brain")):
            if isinstance(brain, dict) and brain.get("id"):
                self.verdict_brain.addItem(str(brain["id"]))
        self._sync_user_buttons(data)
        va = (data.get("verdict_a") or {}).get("verdict", "-")
        vb = (data.get("verdict_b") or {}).get("verdict", "-")
        uv = (data.get("user_verdict") or {}).get("verdict", "-")
        self._set_status(
            f"任务 {data.get('task_id')} · 状态 {data.get('status')} · "
            f"A={va} / B={vb} / 用户={uv}"
        )

    def _sync_user_buttons(self, lease: dict | None) -> None:
        awaiting = isinstance(lease, dict) and lease.get("status") == "awaiting_user_verdict"
        self.approve_btn.setEnabled(awaiting)
        self.reject_btn.setEnabled(awaiting)

    def _assign_brains(self) -> None:
        task_id = self._current_task_id()
        if not task_id:
            self._set_status("请先填写或选择任务 ID。")
            return
        primary = self._brain(self.a_id, self.a_host, self.a_model, self.a_effort)
        reviewer = self._brain(self.b_id, self.b_host, self.b_model, self.b_effort)
        reviewer_arg = reviewer if reviewer["id"] else None
        if not primary["id"] or not primary["host"] or not primary["model"]:
            self._set_status("主脑 A 的 ID / 宿主 / 型号不能为空。")
            return
        if reviewer_arg and (not reviewer_arg["host"] or not reviewer_arg["model"]):
            self._set_status("复审主脑 B 的宿主 / 型号不能为空（或清空 B 的 ID 只用单主脑）。")
            return
        try:
            lease = executor_bridge.assign_brains(
                self.project_getter(), task_id, primary, reviewer_arg)
        except Exception as exc:
            self._set_status(f"分配失败：{exc}")
            return
        self._reload_leases()
        self._select_lease(task_id)
        self._set_status(f"已分配 {lease.get('mode')} 主脑租约 · 状态 {lease.get('status')}")

    def _record_verdict(self) -> None:
        task_id = self._current_task_id()
        brain_id = self.verdict_brain.currentText().strip()
        verdict = self.verdict_value.currentData() or "accepted"
        evidence = self.verdict_evidence.toPlainText().strip()
        if not task_id or not brain_id:
            self._set_status("请选择任务并指定录入裁决的主脑 ID。")
            return
        if not evidence:
            self._set_status("裁决依据不能为空。")
            return
        try:
            lease = executor_bridge.record_brain_verdict(
                self.project_getter(), task_id, brain_id, verdict, evidence)
        except Exception as exc:
            self._set_status(f"录入裁决失败：{exc}")
            return
        self._reload_leases()
        self._select_lease(task_id)
        self._set_status(
            f"已录入 {brain_id} 的 {verdict} 裁决 · 当前状态 {lease.get('status')}")

    def _resolve_user_verdict(self, verdict: str) -> None:
        task_id = self._current_task_id()
        if not task_id:
            self._set_status("请先选择一个任务。")
            return
        note = self.user_note.text().strip() or (
            "用户通过（桌面高级面板）" if verdict == "accepted" else "用户驳回（桌面高级面板）")
        try:
            lease = executor_bridge.resolve_user_verdict(
                self.project_getter(), task_id, verdict, note)
        except Exception as exc:
            self._set_status(f"用户裁决失败：{exc}")
            return
        self._reload_leases()
        self._select_lease(task_id)
        self._set_status(f"用户裁决已记录：{verdict} · 状态 {lease.get('status')}")

    # ---------- worktrees ----------
    def _reload_worktrees(self) -> None:
        self.worktree_list.clear()
        try:
            for wt in worktree_runner.list_task_worktrees(self.project_getter()):
                item = QListWidgetItem(f"{wt['branch']} -> {wt['path']}")
                item.setData(Qt.ItemDataRole.UserRole, wt["task_id"])
                self.worktree_list.addItem(item)
        except Exception as exc:
            self._set_status(f"读取隔离分支失败：{exc}")
        if self.worktree_list.count() == 0:
            empty = QListWidgetItem("当前无进行中的隔离分支")
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.worktree_list.addItem(empty)

    def _selected_worktree_id(self) -> str:
        current = self.worktree_list.currentItem()
        data = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        return str(data or self.wt_task_edit.text().strip())

    def _create_worktree(self) -> None:
        task_id = self.wt_task_edit.text().strip()
        if not task_id:
            self._set_status("请先填写任务 ID 再创建隔离分支。")
            return
        try:
            wt = worktree_runner.create_task_worktree(self.project_getter(), task_id)
        except Exception as exc:
            self._set_status(f"创建隔离分支失败：{exc}")
            return
        self._reload_worktrees()
        self._set_status(f"已创建隔离分支 {wt['branch']} · {wt['path']}")

    def _diff_worktree(self) -> None:
        task_id = self._selected_worktree_id()
        if not task_id:
            self._set_status("请先选择一个进行中的隔离分支。")
            return
        try:
            diff_text = worktree_runner.diff_worktree(self.project_getter(), task_id)
        except Exception as exc:
            self._set_status(f"读取 Diff 失败：{exc}")
            return
        self.diff_view.setPlainText(diff_text or "（当前工作树无未提交改动）")
        self._set_status(f"已读取 {task_id} 的 Diff")

    def _merge_worktree(self) -> None:
        task_id = self._selected_worktree_id()
        if not task_id:
            self._set_status("请先选择一个进行中的隔离分支。")
            return
        answer = QMessageBox.question(
            self, "确认合并隔离分支",
            f"将提交并合并 {task_id} 的隔离分支到当前分支？合并后工作树会被清理。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = worktree_runner.merge_worktree(self.project_getter(), task_id)
        except Exception as exc:
            self._set_status(f"合并失败：{exc}")
            return
        self.diff_view.clear()
        self._reload_worktrees()
        self._set_status(f"已合并 {result['branch']} 并清理工作树")

    def _discard_worktree(self) -> None:
        task_id = self._selected_worktree_id()
        if not task_id:
            self._set_status("请先选择一个进行中的隔离分支。")
            return
        answer = QMessageBox.question(
            self, "确认放弃隔离分支",
            f"放弃 {task_id} 的工作树与临时分支？未合并的改动将丢失。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = worktree_runner.discard_worktree(self.project_getter(), task_id)
        except Exception as exc:
            self._set_status(f"放弃失败：{exc}")
            return
        self.diff_view.clear()
        self._reload_worktrees()
        self._set_status(f"已放弃 {result['branch']} 并清理工作树")


class TasksCleanPanel(QWidget):
    """Spacious, calm task workspace: 1-line prompt bar + task list + live output."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        # Kept for compatibility with older UI checks; execution now uses
        # SingleRunJob/QThread instead of QProcess.
        self.proc = None
        self.run_thread: SingleRunJob | None = None
        self.run_session: single_run.SingleRunSession | None = None
        self.selected_task = None
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(14)

        # Clean Composer Card (Codex-style single prompt bar)
        comp = QFrame()
        comp.setObjectName("Card")
        c_lay = QVBoxLayout(comp)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)
        composer_head = QHBoxLayout()
        composer_title = QLabel("单次指令")
        composer_title.setObjectName("CardTitle")
        self.gate_banner = QLabel("门禁：已移除 --auto 隐式自动批准 · 遵循工作流预算与目录边界")
        self.gate_banner.setObjectName("Muted")
        composer_head.addWidget(composer_title)
        composer_head.addStretch()
        composer_head.addWidget(self.gate_banner)
        c_lay.addLayout(composer_head)

        self.prompt_input = QLineEdit()
        self.prompt_input.setPlaceholderText("输入一项临时执行指令")
        c_lay.addWidget(self.prompt_input)

        ctl = QHBoxLayout()
        self.host_cb = QComboBox()
        self.host_cb.addItems(["Codex", "OpenCode", "WorkBuddy", "Gemini"])
        self.host_cb.currentTextChanged.connect(self._sync_models)
        self.model_cb = QComboBox()
        self.effort_cb = QComboBox()
        self.effort_cb.addItems(["中思考 (medium)", "高思考 (high)", "低思考 (low)", "默认"])
        self._non_gemini_effort_index = self.effort_cb.currentIndex()

        adv_btn = QPushButton("双主脑与分支管理…")
        adv_btn.clicked.connect(self._open_advanced_dialog)
        self.stop_btn = QPushButton("停止")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setVisible(False)
        self.stop_btn.clicked.connect(self._stop_run)
        self.run_btn = QPushButton("运行单次指令")
        self.run_btn.setObjectName("PrimaryBtn")
        self.run_btn.clicked.connect(self._start_run)

        ctl.addWidget(self.host_cb)
        ctl.addWidget(self.model_cb)
        ctl.addWidget(self.effort_cb)
        ctl.addStretch()
        ctl.addWidget(adv_btn)
        ctl.addWidget(self.stop_btn)
        ctl.addWidget(self.run_btn)
        c_lay.addLayout(ctl)

        self.link_label = QLabel("尚未建立单次运行关联")
        self.link_label.setObjectName("Muted")
        self.link_label.setWordWrap(True)
        c_lay.addWidget(self.link_label)

        # Main workspace split: Tasks list (left) + Live output / detail (right)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_card = QFrame()
        left_card.setObjectName("Card")
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(14, 14, 14, 14)
        l_lay.setSpacing(8)
        lh = QHBoxLayout()
        lh_lbl = QLabel("任务记录")
        lh_lbl.setObjectName("CardTitle")
        ref_btn = QPushButton("刷新")
        ref_btn.clicked.connect(self.refresh_all)
        lh.addWidget(lh_lbl)
        lh.addStretch()
        new_btn = QPushButton("新建任务")
        new_btn.setObjectName("PrimaryBtn")
        new_btn.clicked.connect(self._create_task)
        lh.addWidget(new_btn)
        lh.addWidget(ref_btn)
        l_lay.addLayout(lh)

        self.task_list = QListWidget()
        self.task_list.currentItemChanged.connect(lambda current, _previous: self._on_task_clicked(current))
        l_lay.addWidget(self.task_list, 1)
        splitter.addWidget(left_card)

        right_card = QFrame()
        right_card.setObjectName("Card")
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(14, 14, 14, 14)
        r_lay.setSpacing(8)
        self.out_title = QLabel("执行动态")
        self.out_title.setObjectName("CardTitle")
        detail_bar = QHBoxLayout()
        detail_bar.addWidget(self.out_title, 1)
        self.requeue_btn = QPushButton("重新入队")
        self.cancel_task_btn = QPushButton("取消任务")
        self.requeue_btn.clicked.connect(lambda: self._recover_task("requeue"))
        self.cancel_task_btn.clicked.connect(lambda: self._recover_task("cancel"))
        for button in (self.requeue_btn, self.cancel_task_btn):
            button.setEnabled(False)
            detail_bar.addWidget(button)
        r_lay.addLayout(detail_bar)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Consolas", 10))
        self.console.setPlaceholderText("启动任务后，这里会实时显示执行进度和输出；点击左侧任务可查看历史摘要。")
        r_lay.addWidget(self.console, 1)
        splitter.addWidget(right_card)

        splitter.setSizes([320, 720])
        lay.addWidget(splitter, 1)
        lay.addWidget(comp)

        self._sync_models("Codex")

    def _sync_models(self, host_label: str) -> None:
        self.model_cb.clear()
        host = host_label.strip().casefold()
        if host == "gemini":
            if self.effort_cb.isEnabled():
                self._non_gemini_effort_index = self.effort_cb.currentIndex()
            self.effort_cb.setCurrentText("默认")
            self.effort_cb.setEnabled(False)
        elif not self.effort_cb.isEnabled():
            self.effort_cb.setEnabled(True)
            self.effort_cb.setCurrentIndex(self._non_gemini_effort_index)
        models: list[str] = []
        try:
            for card in ModelCardsStore(self.project_getter()).list_cards():
                if card.get("enabled") is not True:
                    continue
                if str(card.get("host") or "").strip().casefold() != host:
                    continue
                model = str(card.get("model") or "").strip()
                if model and model not in models:
                    models.append(model)
        except Exception:
            models = []
        self.model_cb.addItems(models)

    def _effort_key(self) -> str:
        if self.host_cb.currentText().strip().casefold() == "gemini":
            return "default"
        t = self.effort_cb.currentText()
        if "high" in t:
            return "high"
        if "low" in t:
            return "low"
        if "medium" in t:
            return "medium"
        return "default"

    def _create_task(self):
        project = self.project_getter()
        dialog = QDialog(self)
        dialog.setWindowTitle("新建项目任务")
        form = QFormLayout(dialog)
        title, goal, files, acceptance = QLineEdit(), QPlainTextEdit(), QPlainTextEdit(), QPlainTextEdit()
        for field in (goal, files, acceptance):
            field.setMaximumHeight(90)
        files.setPlaceholderText("每行一条项目相对路径")
        acceptance.setPlaceholderText("每行一条可独立核验的验收条件")
        form.addRow("标题", title)
        form.addRow("目标", goal)
        form.addRow("现有文件", files)
        form.addRow("验收条件", acceptance)
        error = QLabel()
        error.setWordWrap(True)
        form.addRow(error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("创建待领取任务")
        request_id = uuid4().hex

        def save():
            try:
                task = Exchange(project).enqueue(
                    title.text().strip(), goal.toPlainText().strip(),
                    [line.strip() for line in files.toPlainText().splitlines() if line.strip()],
                    [line.strip() for line in acceptance.toPlainText().splitlines() if line.strip()],
                    request_id=request_id,
                )
            except Exception as exc:
                error.setText(f"创建失败 · {exc}")
                return
            dialog.accept()
            self.refresh_all(task["id"])

        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        dialog.resize(500, dialog.sizeHint().height())
        dialog.exec()

    def _refresh_gate_banner(self, project=None) -> None:
        try:
            settings = ModelCardsStore(project or self.project_getter()).get_workflow_settings()
            if not settings.get("enabled", True):
                self.gate_banner.setText("门禁已关闭（workflow.enabled=false）· 单次派发已拦截")
                return
            scope = settings.get("model_scope", "all")
            budget_on = bool(settings.get("enforce_paid_budget") or settings.get("enforce_model_call_limit"))
            budget_txt = f"预算门禁启用 (¥{settings.get('task_budget_cny', 1.0)}/次)" if budget_on else "预算门禁未锁"
            self.gate_banner.setText(f"门禁：scope={scope} · {budget_txt} · 无 --auto")
        except Exception:
            self.gate_banner.setText("门禁：已移除 --auto 隐式自动批准 · 遵循目录边界")

    def refresh_all(self, select_id=None, project=None) -> None:
        self._refresh_gate_banner(project)
        self.selected_task = None
        self.requeue_btn.setEnabled(False)
        self.cancel_task_btn.setEnabled(False)
        self.task_list.clear()
        state_cn = {
            "queued": "待处理", "running": "进行中", "review": "待验收",
            "accepted": "已完成", "blocked": "受阻", "cancelled": "已取消",
        }
        try:
            ex = Exchange(project or self.project_getter())
            for item in ex.list_tasks(limit=50):
                tag = state_cn.get(item["state"], item["state"])
                li = QListWidgetItem(f"[{tag}]  {item['title']}")
                row = dict(item)
                row["_project"] = str(ex.project)
                li.setData(Qt.ItemDataRole.UserRole, row)
                self.task_list.addItem(li)
                if item["id"] == select_id:
                    self.task_list.setCurrentItem(li)
        except Exception as exc:
            self.out_title.setText("任务记录读取失败")
            self.console.setPlainText(str(exc))

    def _on_task_clicked(self, item: QListWidgetItem) -> None:
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            return
        try:
            project = data.get("_project") or self.project_getter()
            full = Exchange(project).get(data["id"])
            self.selected_task = (project, full)
            can_recover = full["state"] in {"blocked", "running"} and isinstance(full.get("claim"), str)
            self.requeue_btn.setEnabled(can_recover)
            self.cancel_task_btn.setEnabled(can_recover)
            self.out_title.setText(full["body"]["title"])
            lines = [
                f"状态：{full['state']}  |  执行端：{full.get('worker') or '未领取'}",
                f"\n目标：\n{full['body']['goal']}",
                f"\n任务编号：{full['id']}",
                "\n文件范围：\n" + "\n".join(full["body"]["files"]),
                "\n验收条件：\n" + "\n".join(full["body"]["acceptance"]),
            ]
            if full.get("result"):
                lines.append(f"\n交付摘要：\n{full['result'].get('summary', '')}")
            if full.get("review"):
                lines.append(f"\n验收结论：{full['review'].get('verdict')} — {full['review'].get('independent_evidence', '')}")
            self.console.setPlainText("\n".join(lines))
        except Exception as exc:
            self.selected_task = None
            self.requeue_btn.setEnabled(False)
            self.cancel_task_btn.setEnabled(False)
            self.console.setPlainText(f"读取详情失败：{exc}")

    def _recover_task(self, action):
        if self.selected_task is None:
            return
        project, task = self.selected_task
        label = "重新入队" if action == "requeue" else "取消任务"
        reason, confirmed = QInputDialog.getText(
            self, label, "请先确认原执行者已停止，再填写原因。")
        if not confirmed:
            return
        try:
            Exchange(project).recover(task["id"], reason.strip(), action=action, expected_claim=task["claim"])
        except Exception as exc:
            QMessageBox.warning(self, "任务状态未更新", str(exc))
        self.refresh_all(task["id"])

    def _start_run(self) -> None:
        if self.run_thread is not None and self.run_thread.isRunning():
            return
        prompt = self.prompt_input.text().strip()
        if not prompt:
            return
        host = self.host_cb.currentText().strip().casefold()
        model = self.model_cb.currentText().strip()
        effort = self._effort_key()
        # Bind the project before the worker starts; switching projects later
        # must never redirect this run's task, call or ledger.
        work_dir = self.project_getter()
        decision = evaluate_dispatch(work_dir, host=host, model=model, effort=effort)
        if not decision["allow"]:
            reason = decision["reason"]
            self.gate_banner.setText(f"门禁拦截：{reason}")
            QMessageBox.warning(self, "派发门禁已拦截", reason)
            return
        try:
            mss.build_switch_spec(host, "worker", model, effort)
        except Exception as exc:
            QMessageBox.information(self, "当前模型不支持该档次", str(exc))
            return

        try:
            session = single_run.SingleRunSession(
                work_dir, host=host, model=model, effort=effort, prompt=prompt,
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法建立单次运行", str(exc))
            return

        self.run_session = session
        self.out_title.setText(
            f"正在运行 · {self.host_cb.currentText()} ({model}) · 项目已固定")
        self.console.clear()
        self.console.appendPlainText(f"开始执行：{prompt}\n")
        self.link_label.setText("正在建立 task_id → call_id 关联…")
        self.run_btn.setEnabled(False)
        self.stop_btn.setVisible(True)
        self.stop_btn.setEnabled(True)

        self.run_thread = SingleRunJob(session, self)
        self.run_thread.completed.connect(self._on_run_completed)
        self.run_thread.finished.connect(self._on_thread_finished)
        self.run_thread.start()

    def _on_run_completed(self, result: dict) -> None:
        result = result if isinstance(result, dict) else {}
        outcome = result.get("outcome") or ("未启动" if not result.get("started") else "未知")
        bound_project = result.get("project_root") or self.project_getter()
        # Refresh against the project bound at start; a later project switch
        # must not make this run's task disappear or open another ledger.
        if result.get("task_id"):
            self.refresh_all(result["task_id"], project=bound_project)
        else:
            self.refresh_all(project=bound_project)

        output = str(result.get("output") or "")
        error = str(result.get("error") or result.get("reason") or "")
        if output:
            self.console.appendPlainText(output.rstrip("\n"))
        if error:
            self.console.appendPlainText(f"\n{error}")
        if result.get("allowed") is False:
            self.gate_banner.setText(f"门禁拦截：{result.get('reason', '')}")
        status_note = (
            "待人工确认（非独立验收）"
            if (result.get("task_state") == "review" and not result.get("accepted"))
            else "已记录"
        )
        self.console.appendPlainText(
            f"\n执行结束 · outcome={outcome} · task_state={result.get('task_state')} · {status_note}")
        self.out_title.setText(
            f"单次运行 · {self.host_cb.currentText()} · {outcome} · {status_note}")
        self.link_label.setText(self._format_link(result))
        self.run_btn.setEnabled(True)
        self.stop_btn.setVisible(False)

    def _on_thread_finished(self) -> None:
        thread = self.run_thread
        self.run_thread = None
        if thread is not None:
            thread.deleteLater()

    @staticmethod
    def _format_usage(observations: list | None, usage: dict | None) -> str:
        by_metric: dict[str, str] = {}
        if isinstance(observations, list):
            for obs in observations:
                if not isinstance(obs, dict):
                    continue
                metric = obs.get("metric")
                if metric in ("input_tokens", "output_tokens"):
                    if obs.get("quality") == "unknown" or obs.get("value") is None:
                        by_metric[metric] = "未知"
                    else:
                        by_metric[metric] = str(obs.get("value"))
        if isinstance(usage, dict):
            for metric in ("input_tokens", "output_tokens"):
                if metric not in by_metric and metric in usage:
                    val = usage[metric]
                    by_metric[metric] = "未知" if val is None else str(val)
        return f"in:{by_metric.get('input_tokens', '未知')}/out:{by_metric.get('output_tokens', '未知')}"

    @classmethod
    def _format_link(cls, result: dict) -> str:
        requested = result.get("requested_config")
        applied = result.get("applied_config")
        ledger = result.get("ledger_result") or {}
        ledger_outcome = ledger.get("outcome") if isinstance(ledger, dict) else None
        status_note = (
            "待人工确认(非独立验收)"
            if (result.get("task_state") == "review" and not result.get("accepted"))
            else "已记录"
        )
        tokens_text = cls._format_usage(result.get("observations"), result.get("usage"))
        parts = [
            f"task_id={result.get('task_id') or '-'}",
            f"call_id={result.get('call_id') or '-'}",
            f"attempt={result.get('attempt')}",
            f"outcome={result.get('outcome') or '-'}",
            f"task_state={result.get('task_state') or '-'}",
            f"status={status_note}",
            f"tokens={tokens_text}",
            f"requested={json.dumps(requested, ensure_ascii=False) if requested else '-'}",
            f"applied={json.dumps(applied, ensure_ascii=False) if applied else '-'}",
            f"ledger={ledger_outcome or '-'}",
        ]
        return " · ".join(parts)

    def _stop_run(self) -> None:
        if self.run_session is not None:
            self.run_session.cancel("用户点击停止")
            self.stop_btn.setEnabled(False)
            self.console.appendPlainText("\n已请求取消；等待执行器结束并记账。")

    def _open_advanced_dialog(self) -> None:
        AdvancedControlDialog(self.project_getter, self).exec()
