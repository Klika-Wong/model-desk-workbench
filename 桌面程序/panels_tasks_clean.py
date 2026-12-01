"""Clean Codex-style Tasks & Live Execution Panel (low-frequency controls tucked into a dialog)."""
from __future__ import annotations

from pathlib import Path
import shutil
import time

from PySide6.QtCore import QProcess, Qt
from PySide6.QtGui import QFont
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
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

import executor_bridge
import model_strength_switch as mss
from project_connector import Exchange
import worktree_runner


class TasksCleanPanel(QWidget):
    """Spacious, calm task workspace: 1-line prompt bar + task list + live output."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self.proc: QProcess | None = None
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

        self.prompt_input = QLineEdit()
        self.prompt_input.setPlaceholderText("告诉工作台你想做什么…（按回车或点击右侧开始执行）")
        self.prompt_input.returnPressed.connect(self._start_run)
        c_lay.addWidget(self.prompt_input)

        ctl = QHBoxLayout()
        self.host_cb = QComboBox()
        self.host_cb.addItems(["Codex", "OpenCode", "WorkBuddy"])
        self.host_cb.currentTextChanged.connect(self._sync_models)
        self.model_cb = QComboBox()
        self.effort_cb = QComboBox()
        self.effort_cb.addItems(["中思考 (medium)", "高思考 (high)", "低思考 (low)", "默认"])

        adv_btn = QPushButton("双主脑与分支管理…")
        adv_btn.clicked.connect(self._open_advanced_dialog)
        self.stop_btn = QPushButton("停止")
        self.stop_btn.setObjectName("DangerBtn")
        self.stop_btn.setVisible(False)
        self.stop_btn.clicked.connect(self._stop_run)
        self.run_btn = QPushButton("开始执行")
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
        lay.addWidget(comp)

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
        lh.addWidget(ref_btn)
        l_lay.addLayout(lh)

        self.task_list = QListWidget()
        self.task_list.itemClicked.connect(self._on_task_clicked)
        l_lay.addWidget(self.task_list, 1)
        splitter.addWidget(left_card)

        right_card = QFrame()
        right_card.setObjectName("Card")
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(14, 14, 14, 14)
        r_lay.setSpacing(8)
        self.out_title = QLabel("执行动态")
        self.out_title.setObjectName("CardTitle")
        r_lay.addWidget(self.out_title)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Consolas", 10))
        self.console.setPlaceholderText("启动任务后，这里会实时显示执行进度和输出；点击左侧任务可查看历史摘要。")
        r_lay.addWidget(self.console, 1)
        splitter.addWidget(right_card)

        splitter.setSizes([320, 720])
        lay.addWidget(splitter, 1)

        self._sync_models("Codex")

    def _sync_models(self, host_label: str) -> None:
        self.model_cb.clear()
        m = {
            "Codex": ["gpt-6-astra", "gpt-5.6-sol", "gpt-5.6-terra"],
            "OpenCode": ["opencode-go/deepseek-v4.1-flash"],
            "WorkBuddy": ["deepseek-v4-pro", "hy4flash", "hy4flash-free", "deepseek-v4.1-flash"],
        }
        self.model_cb.addItems(m.get(host_label, []))

    def _effort_key(self) -> str:
        t = self.effort_cb.currentText()
        if "high" in t:
            return "high"
        if "low" in t:
            return "low"
        if "medium" in t:
            return "medium"
        return "default"

    def refresh_all(self) -> None:
        self.task_list.clear()
        state_cn = {
            "queued": "待处理", "running": "进行中", "review": "待验收",
            "accepted": "已完成", "blocked": "受阻", "cancelled": "已取消",
        }
        try:
            ex = Exchange(self.project_getter())
            for item in ex.list_tasks(limit=50):
                tag = state_cn.get(item["state"], item["state"])
                li = QListWidgetItem(f"[{tag}]  {item['title']}")
                li.setData(Qt.ItemDataRole.UserRole, item)
                self.task_list.addItem(li)
        except Exception:
            pass

    def _on_task_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            return
        try:
            full = Exchange(self.project_getter()).get(data["id"])
            self.out_title.setText(full["body"]["title"])
            lines = [
                f"状态：{full['state']}  |  执行端：{full.get('worker') or '未领取'}",
                f"\n目标：\n{full['body']['goal']}",
            ]
            if full.get("result"):
                lines.append(f"\n交付摘要：\n{full['result'].get('summary', '')}")
            if full.get("review"):
                lines.append(f"\n验收结论：{full['review'].get('verdict')} — {full['review'].get('independent_evidence', '')}")
            self.console.setPlainText("\n".join(lines))
        except Exception as exc:
            self.console.setPlainText(f"读取详情失败：{exc}")

    def _start_run(self) -> None:
        prompt = self.prompt_input.text().strip()
        if not prompt:
            return
        host = self.host_cb.currentText().lower()
        model = self.model_cb.currentText()
        effort = self._effort_key()
        try:
            spec = mss.build_switch_spec(host, "worker", model, effort)
        except Exception as exc:
            QMessageBox.information(self, "当前模型不支持该档次", str(exc))
            return

        work_dir = self.project_getter()
        if host == "workbuddy":
            self.console.appendPlainText(f"已校验 WorkBuddy 参数：{model}（{spec['acp_options']}）")
            return

        if host == "codex":
            prog = shutil.which("powershell.exe") or "powershell.exe"
            codex_ps1 = str(Path.home() / "AppData/Roaming/npm/codex.ps1")
            args = ["-ExecutionPolicy", "Bypass", "-File", codex_ps1, "exec", "--approve-for-me",
                    "-C", work_dir, "-c", "mcp_servers={}", *spec["cli_args"], prompt]
        else:
            prog = str(Path.home() / "AppData/Local/Programs/ai.opencode.desktop/resources/opencode-cli.exe")
            args = ["run", "--standalone", "--auto", *spec["cli_args"], prompt]

        self.out_title.setText(f"正在运行 · {self.host_cb.currentText()} ({model})")
        self.console.clear()
        self.console.appendPlainText(f"开始执行：{prompt}\n")
        self.proc = QProcess(self)
        self.proc.setWorkingDirectory(work_dir)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_out)
        self.proc.finished.connect(self._on_done)
        self.run_btn.setEnabled(False)
        self.stop_btn.setVisible(True)
        self.proc.start(prog, args)

    def _on_out(self) -> None:
        if self.proc:
            txt = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
            if txt:
                self.console.appendPlainText(txt.rstrip("\n"))

    def _on_done(self, code: int, _st) -> None:
        self.console.appendPlainText(f"\n执行结束（退出码 {code}）")
        self.run_btn.setEnabled(True)
        self.stop_btn.setVisible(False)
        self.refresh_all()

    def _stop_run(self) -> None:
        if self.proc and self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.terminate()

    def _open_advanced_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("双主脑分配与并行分支管理")
        dlg.resize(560, 420)
        d_lay = QVBoxLayout(dlg)
        d_lay.setContentsMargins(16, 16, 16, 16)
        d_lay.setSpacing(10)

        d_lay.addWidget(QLabel("当前项目双主脑租约与分歧："))
        lease_lw = QListWidget()
        try:
            for ls in executor_bridge.list_leases(self.project_getter()):
                pa = (ls.get("primary_brain") or {}).get("id", "-")
                pb = (ls.get("reviewer_brain") or {}).get("id", "-")
                lease_lw.addItem(f"{ls['task_id'][:10]} · {ls['mode']} · {ls['status']} (A:{pa} / B:{pb})")
        except Exception:
            pass
        if lease_lw.count() == 0:
            lease_lw.addItem("暂无双主脑分配记录")
        d_lay.addWidget(lease_lw, 1)

        d_lay.addWidget(QLabel("并行隔离分支（Git Worktree）："))
        wt_lw = QListWidget()
        try:
            for wt in worktree_runner.list_task_worktrees(self.project_getter()):
                wt_lw.addItem(f"{wt['branch']} -> {wt['path']}")
        except Exception:
            pass
        if wt_lw.count() == 0:
            wt_lw.addItem("当前无进行中的隔离分支")
        d_lay.addWidget(wt_lw, 1)

        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dlg.accept)
        d_lay.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        dlg.exec()
