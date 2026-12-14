"""Desktop entry point for manually reviewed, project-owned collaboration stages."""
from __future__ import annotations

from pathlib import Path
import os
from threading import Event
from uuid import uuid4

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QApplication, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from dispatch_policy import evaluate_dispatch
from model_cards import ModelCardsStore
from stage_controller import StageController, StageWorkflowError
import stage_executors


def _find_gemini_desktop_exe() -> Path | None:
    """Locate the newest installed Google Gemini Windows desktop executable."""
    local_app = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    base = local_app / "Google" / "Gemini"
    if not base.is_dir():
        return None
    candidates = [p for p in base.glob("app-*/Gemini.exe") if p.is_file()]
    if not candidates:
        return None

    def _version_key(exe: Path) -> tuple:
        raw = exe.parent.name.removeprefix("app-")
        parts = []
        for token in raw.split("."):
            parts.append((0, int(token)) if token.isdigit() else (1, token))
        return (tuple(parts), exe.stat().st_mtime)

    return max(candidates, key=_version_key)


class DesktopResultDialog(QDialog):
    """Modal dialog for pasting or loading a Gemini Desktop reply with guardrails."""

    def __init__(self, stage_title: str, expected_prompt: str = "", parent=None):
        super().__init__(parent)
        self.expected_prompt = expected_prompt.strip()
        self.setWindowTitle("提交 Gemini 桌面结果")
        self.resize(560, 400)

        layout = QVBoxLayout(self)
        hint = QLabel(
            f"阶段：{stage_title}\n"
            "请粘贴 Gemini 桌面版的完整回复（此路径为人工交接，Token 用量记为未知）。"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.clipboard_note = QLabel("")
        self.clipboard_note.setWordWrap(True)
        layout.addWidget(self.clipboard_note)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("在此粘贴 Gemini 的完整回复…")
        layout.addWidget(self.editor, 1)

        tools = QHBoxLayout()
        self.paste_btn = QPushButton("从剪贴板填入")
        self.paste_btn.clicked.connect(lambda: self._load_from_clipboard(user_triggered=True))
        tools.addWidget(self.paste_btn)
        tools.addStretch(1)
        layout.addLayout(tools)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("提交结果")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load_from_clipboard(user_triggered=False)

    def _load_from_clipboard(self, *, user_triggered: bool) -> None:
        text = (QApplication.clipboard().text() or "").strip()
        if not text:
            if user_triggered:
                self.clipboard_note.setText("剪贴板为空，请先在 Gemini 中复制回复。")
            return
        if self.expected_prompt and text == self.expected_prompt:
            self.clipboard_note.setText("剪贴板仍是阶段提示词，请先在 Gemini 中发送并复制模型回复。")
            return
        self.editor.setPlainText(text)
        self.clipboard_note.setText("已从剪贴板填入内容，请核对后提交。")

    def _validate_and_accept(self) -> None:
        text = self.result_text()
        if not text:
            QMessageBox.warning(self, "内容为空", "请先粘贴 Gemini 的回复内容。")
            return
        if self.expected_prompt and text == self.expected_prompt:
            QMessageBox.warning(
                self,
                "疑似误提交提示词",
                "当前内容与阶段提示词完全一致，请粘贴 Gemini 的实际回复后再提交。",
            )
            return
        self.accept()

    def result_text(self) -> str:
        return self.editor.toPlainText().strip()


class StageJob(QThread):
    def __init__(self, controller, goal_id, stage_id, parent):
        super().__init__(parent)
        self.controller = controller
        self.goal_id = goal_id
        self.stage_id = stage_id
        self.cancel_event = Event()
        self.result = {}
        self.error = ""

    def run(self):
        root = self.controller.project_root
        context_audit: dict | None = None
        try:
            store = ModelCardsStore(root)
            runners = {
                "opencode": stage_executors.run_opencode_stage,
                "codex": stage_executors.run_codex_stage,
                "workbuddy": stage_executors.run_workbuddy_stage,
                "gemini": stage_executors.run_gemini_stage,
            }

            # Refuse dispatch up front when an explicit archive selection is
            # missing or belongs to another task/session/project.
            context_spec = stage_executors.load_stage_context(
                root, self.goal_id, self.stage_id)
            if context_spec:
                stage_executors.validate_stage_context(root, context_spec)

            def run_stage(stage, handoff):
                nonlocal context_audit
                decision = evaluate_dispatch(
                    root,
                    host=stage["executor"],
                    model=stage["model"],
                    effort=stage.get("effort", "medium"),
                )
                if not decision["allow"]:
                    raise StageWorkflowError(decision["reason"])
                selected = dict(stage)
                if context_spec:
                    selected["context"] = context_spec
                host = stage["executor"].casefold()
                options = {"cancel_event": self.cancel_event}
                if host == "workbuddy":
                    config = store.get_workbuddy_config()
                    options.update(
                        wb_home=config.get("home") or stage_executors.DEFAULT_WB_HOME,
                        wb_profile=config.get("profile") or stage_executors.DEFAULT_WB_PROFILE,
                    )
                result = runners[host](root, selected, handoff, **options)
                if isinstance(result, dict) and isinstance(result.get("context_audit"), dict):
                    context_audit = result["context_audit"]
                return result

            self.result = self.controller.run_stage_with_runner(
                self.goal_id, self.stage_id, uuid4().hex, run_stage,
            )
            if self.result.get("acquired"):
                dispatch_id = self.result["dispatch_id"]
                if context_audit is not None:
                    stage_executors.record_context_audit(
                        root, self.goal_id, self.stage_id, dispatch_id, context_audit)
                folder = root / ".workbench" / "stage-outputs"
                destination = folder / self.goal_id / self.stage_id / f"{dispatch_id}.md"
                resolved = destination.resolve()
                if resolved != destination or not resolved.is_relative_to(folder):
                    raise StageWorkflowError("阶段输出路径超出项目范围")
                resolved.parent.mkdir(parents=True, exist_ok=True)
                with resolved.open("x", encoding="utf-8") as stream:
                    stream.write(self.result["output"])
        except Exception as exc:
            self.error = str(exc)


class SelectComboBox(QComboBox):
    """QComboBox with .text() / .setText() compatibility for automated tests."""

    def setText(self, value: str) -> None:
        self.setCurrentText(value)

    def text(self) -> str:
        return self.currentText()


class NewGoalDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("新建两阶段协作目标")
        self.resize(560, 520)
        try:
            self.project_root = parent.project_getter()
        except Exception:
            self.project_root = None
        layout = QVBoxLayout(self)
        header = QFormLayout()
        self.title = QLineEdit()
        header.addRow("目标", self.title)
        layout.addLayout(header)
        self.forms = []
        self.context_inputs = []
        for number, title in ((1, "阶段一"), (2, "阶段二 · 阶段一验收后可运行")):
            group = QGroupBox(title)
            form = QFormLayout(group)
            name, artifacts = QLineEdit(), QLineEdit()
            executor = QComboBox()
            executor.addItems(["OpenCode", "Codex", "WorkBuddy", "Gemini CLI", "Gemini Desktop"])
            executor.setCurrentIndex(number - 1)
            model = SelectComboBox()
            model.setEditable(True)
            effort = SelectComboBox()
            effort.setEditable(True)
            effort.addItems(["medium", "high", "low", "enabled"])
            executor.currentTextChanged.connect(
                lambda text, m=model, e=effort: self._on_executor_changed(text, m, e)
            )
            prompt = QPlainTextEdit()
            prompt.setMaximumHeight(68)
            artifacts.setPlaceholderText("项目相对路径，以逗号分隔")
            context_blocks = QLineEdit()
            context_blocks.setPlaceholderText("可选：归档压缩块 ID，多个以逗号分隔")
            self._on_executor_changed(executor.currentText(), model, effort)
            for label, field in (("名称", name), ("执行端", executor), ("型号", model),
                                 ("思考档次", effort), ("任务说明", prompt), ("预期产物", artifacts),
                                 ("归档块 ID", context_blocks)):
                form.addRow(label, field)
            self.forms.append((name, executor, model, effort, prompt, artifacts))
            self.context_inputs.append(context_blocks)
            layout.addWidget(group)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_executor_changed(self, executor_text: str, model_field: QComboBox,
                             effort_field: QComboBox | None = None) -> None:
        """Offer only enabled project model cards, so the UI cannot mint unknown models."""
        model_field.clear()
        host = executor_text.strip().casefold().replace(" ", "-")
        if host == "gemini-cli":
            host = "gemini"
        if effort_field is not None:
            effort_field.clear()
            effort_field.addItems(["default"] if host == "gemini" else
                                  ["medium", "high", "low", "enabled"])
        models: list[str] = []
        if self.project_root:
            try:
                for card in ModelCardsStore(self.project_root).list_cards():
                    if card.get("enabled") is not True:
                        continue
                    if str(card.get("host") or "").strip().casefold() != host:
                        continue
                    model = str(card.get("model") or "").strip()
                    if model and model not in models:
                        models.append(model)
            except Exception:
                models = []
        if models:
            model_field.setEditable(False)
            model_field.addItems(models)
            return
        model_field.setEditable(True)
        if host == "workbuddy":
            model_field.addItems(["hy4flash-free"])
        elif host == "opencode":
            model_field.addItems(["opencode-go/deepseek-v4.1-flash"])
        elif host == "gemini":
            model_field.addItems(["gemini-3.1-flash-lite"])
        elif host == "gemini-desktop":
            model_field.addItems(["manual"])
        else:
            model_field.addItems(["gpt-6-astra", "gpt-5.6-sol", "gpt-5.6-terra"])

    def stage_specs(self):
        stages = []
        for number, (name, executor, model, effort, prompt, artifacts) in enumerate(self.forms, 1):
            stages.append({
                "stage_id": f"s{number}",
                "title": name.text().strip(),
                "depends_on": None if number == 1 else "s1",
                "executor": ("gemini" if executor.currentText() == "Gemini CLI"
                             else executor.currentText().casefold().replace(" ", "-")),
                "model": model.currentText().strip(),
                "effort": effort.currentText().strip(),
                "prompt": prompt.toPlainText().strip(),
                "expected_artifacts": [p.strip() for p in artifacts.text().split(",") if p.strip()],
            })
        return stages

    def context_specs(self, goal_id):
        """Explicit archive selections keyed by stage, scoped to this goal."""
        specs = {}
        for number, field in enumerate(self.context_inputs, 1):
            block_ids = [item.strip() for item in field.text().split(",") if item.strip()]
            if block_ids:
                specs[f"s{number}"] = {
                    "task_id": goal_id,
                    "block_ids": block_ids,
                }
        return specs

    def accept(self):
        if not self.title.text().strip() or any(
            not all(stage[key] for key in ("title", "model", "effort", "prompt", "expected_artifacts"))
            for stage in self.stage_specs()
        ):
            QMessageBox.warning(self, "缺少目标信息", "请填写目标名称与每个阶段的全部字段。")
            return
        super().accept()


class StagesPanel(QWidget):
    def __init__(self, project_getter):
        super().__init__()
        self.project_getter = project_getter
        self.job = None
        self._desktop_prompts: dict[tuple[str, str], str] = {}
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.new_button = QPushButton("新建协作目标…")
        self.new_button.clicked.connect(self._new_goal)
        self.recover_button = QPushButton("重启后恢复")
        self.recover_button.clicked.connect(self._recover)
        self.status = QLabel()
        self.status.setWordWrap(True)
        bar.addWidget(self.new_button)
        bar.addWidget(self.recover_button)
        bar.addWidget(self.status, 1)
        layout.addLayout(bar)

        split = QSplitter()
        self.goals = QListWidget()
        self.goals.setAccessibleName("协作目标")
        self.goals.currentItemChanged.connect(self._show_goal)
        split.addWidget(self.goals)
        right = QWidget()
        details = QVBoxLayout(right)
        self.stages = QListWidget()
        self.stages.setAccessibleName("目标阶段")
        self.stages.currentItemChanged.connect(self._show_stage)
        details.addWidget(self.stages, 1)
        actions = QHBoxLayout()
        self.actions = {}
        for label, handler, states in (
            ("运行就绪阶段", self._run, ("ready", "failed")),
            ("重复制桌面提示", self._recopy_desktop_prompt, ("in_flight",)),
            ("提交桌面结果…", self._submit_desktop, ("in_flight",)),
            ("验收通过…", self._accept, ("submitted",)),
            ("退回…", self._reject, ("submitted",)),
            ("取消阶段…", self._cancel, ("ready", "failed", "waiting", "submitted", "in_flight", "pending_recovery")),
            ("确认重新入队…", self._requeue, ("pending_recovery",)),
            ("重新校验交接", self._reverify, ("waiting",)),
        ):
            button = QPushButton(label)
            button.clicked.connect(handler)
            actions.addWidget(button)
            self.actions[label] = (button, states)
        details.addLayout(actions)
        self.output = QPlainTextEdit()
        self.output.setAccessibleName("阶段输出")
        self.output.setReadOnly(True)
        details.addWidget(self.output, 1)
        split.addWidget(right)
        split.setStretchFactor(1, 3)
        layout.addWidget(split, 1)
        self._show_stage()

    def _controller(self):
        return StageController(self.project_getter())

    def _selection(self):
        goal = self.goals.currentItem()
        stage = self.stages.currentItem()
        return (goal.data(Qt.ItemDataRole.UserRole) if goal else None,
                stage.data(Qt.ItemDataRole.UserRole) if stage else None)

    def refresh_all(self):
        goal_id, stage = self._selection()
        self.goals.clear()
        try:
            for goal in self._controller().list_goals():
                item = QListWidgetItem(f"{goal['title']} · {goal['status']}")
                item.setData(Qt.ItemDataRole.UserRole, goal["goal_id"])
                self.goals.addItem(item)
                if goal["goal_id"] == goal_id:
                    self.goals.setCurrentItem(item)
            if self.goals.currentItem() is None and self.goals.count():
                self.goals.setCurrentRow(0)
            if stage:
                for index in range(self.stages.count()):
                    if self.stages.item(index).data(Qt.ItemDataRole.UserRole)["stage_id"] == stage["stage_id"]:
                        self.stages.setCurrentRow(index)
                        break
        except Exception as exc:
            self.status.setText(str(exc))

    def _show_goal(self, *_):
        self.stages.clear()
        goal_id, _ = self._selection()
        if not goal_id:
            return
        try:
            goal = self._controller().get_goal(goal_id)
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.dispatches = {d["dispatch_id"]: d for d in goal["dispatches"]}
        for stage in goal["stages"]:
            sha = (stage.get("handoff_sha256") or "—")[:12]
            text = f"{stage['title']} · {stage['executor']} / {stage['model']} · {stage['state']} · {sha}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, stage)
            self.stages.addItem(item)
        self.stages.setCurrentRow(0)

    def _show_stage(self, *_):
        _, stage = self._selection()
        state = stage["state"] if stage else None
        busy = self.job is not None
        self.recover_button.setEnabled(not busy)
        for label, (button, states) in self.actions.items():
            desktop_only = label in ("提交桌面结果…", "重复制桌面提示")
            button.setEnabled(state in states and (not desktop_only or stage.get("executor") == "gemini-desktop")
                              and (not busy or label == "取消阶段…"))
        dispatch = self.dispatches.get(stage.get("active_dispatch_id"), {}) if stage else {}
        self.output.setPlainText("\n".join(s for s in (dispatch.get("output"), dispatch.get("error")) if s))

    def _apply(self, operation, message):
        try:
            result = operation()
        except Exception as exc:
            self.status.setText(str(exc))
            self.refresh_all()
            return None
        self.status.setText(message)
        self.refresh_all()
        return result

    def _new_goal(self):
        dialog = NewGoalDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            goal_id = f"goal-{uuid4().hex[:12]}"
            root = self.project_getter()
            try:
                for stage_id, spec in dialog.context_specs(goal_id).items():
                    # Validate scope/existence before creating the goal, so a
                    # missing or foreign archive block never looks dispatched.
                    stage_executors.validate_stage_context(root, spec)
                    stage_executors.save_stage_context(root, goal_id, stage_id, spec)
            except Exception as exc:
                self.status.setText(str(exc))
                QMessageBox.warning(self, "归档块不可用", str(exc))
                return
            result = self._apply(
                lambda: self._controller().create_goal(goal_id, dialog.title.text().strip(), dialog.stage_specs()),
                "协作目标已创建",
            )
            if result:
                for index in range(self.goals.count()):
                    if self.goals.item(index).data(Qt.ItemDataRole.UserRole) == goal_id:
                        self.goals.setCurrentRow(index)
                        break

    def _run(self):
        goal_id, stage = self._selection()
        if self.job is not None or not stage or stage["state"] not in ("ready", "failed"):
            return
        decision = evaluate_dispatch(
            self.project_getter(),
            host=stage["executor"],
            model=stage["model"],
            effort=stage.get("effort", "medium"),
        )
        if not decision["allow"]:
            self.status.setText(decision["reason"])
            QMessageBox.warning(self, "派发门禁已拦截", decision["reason"])
            return
        if stage["executor"] == "gemini-desktop":
            self._run_desktop(goal_id, stage)
            return
        try:
            self.job = StageJob(self._controller(), goal_id, stage["stage_id"], self)
        except Exception as exc:
            self.status.setText(str(exc))
            return
        self.job.finished.connect(self._finished)
        self.status.setText(f"正在运行 {stage['title']} · {stage['executor']} / {stage['model']}")
        self._show_stage()
        self.job.start()

    def _desktop_prompt_for(self, root: Path, goal_id: str, stage: dict, upstream_handoff: dict | None = None) -> tuple[str, dict | None]:
        if upstream_handoff is None and stage.get("depends_on"):
            goal = self._controller().get_goal(goal_id)
            dep = next((s for s in goal["stages"] if s["stage_id"] == stage["depends_on"]), None)
            if dep and dep.get("handoff"):
                upstream_handoff = dep["handoff"]
        return stage_executors.prepare_stage_prompt(root, stage, upstream_handoff)

    def _run_desktop(self, goal_id, stage):
        root = Path(self.project_getter()).resolve()
        exe = _find_gemini_desktop_exe()
        if exe is None:
            self.status.setText("未找到 Gemini 桌面应用（请检查 %LOCALAPPDATA%\\Google\\Gemini\\app-*\\Gemini.exe）")
            return
        try:
            context_spec = stage_executors.load_stage_context(root, goal_id, stage["stage_id"])
            if context_spec:
                stage_executors.validate_stage_context(root, context_spec)
        except Exception as exc:
            self.status.setText(str(exc))
            return

        controller = self._controller()
        claim = None
        audit = None
        try:
            claim = controller.acquire_dispatch(goal_id, stage["stage_id"], uuid4().hex)
            if not claim["acquired"]:
                self.status.setText("该阶段已有运行记录")
                return
            prompt, audit = self._desktop_prompt_for(root, goal_id, claim["stage"], claim["upstream_handoff"])
            self._desktop_prompts[(goal_id, stage["stage_id"])] = prompt
            QApplication.clipboard().setText(prompt)
            os.startfile(str(exe))
        except Exception as exc:
            if claim and claim.get("acquired"):
                controller.complete_dispatch(goal_id, stage["stage_id"], claim["dispatch_id"],
                                             ok=False, error=str(exc))
            self.status.setText(str(exc))
            self.refresh_all()
            return
        msg = "阶段提示已复制并打开 Gemini；粘贴发送后将结果填回工作台"
        if audit and audit.get("block_ids"):
            msg += f" · 归档来源 {len(audit['block_ids'])} 块"
        self.status.setText(msg)
        self.refresh_all()

    def _recopy_desktop_prompt(self):
        goal_id, stage = self._selection()
        if not stage or stage["executor"] != "gemini-desktop" or stage["state"] != "in_flight":
            return
        root = Path(self.project_getter()).resolve()
        key = (goal_id, stage["stage_id"])
        prompt = self._desktop_prompts.get(key)
        if not prompt:
            try:
                prompt, _ = self._desktop_prompt_for(root, goal_id, stage)
                self._desktop_prompts[key] = prompt
            except Exception as exc:
                self.status.setText(str(exc))
                return
        QApplication.clipboard().setText(prompt)
        exe = _find_gemini_desktop_exe()
        if exe is not None:
            try:
                os.startfile(str(exe))
            except OSError:
                pass
        self.status.setText("已重新复制阶段提示到剪贴板，请在 Gemini 中粘贴发送")

    def _submit_desktop(self):
        goal_id, stage = self._selection()
        if not stage or stage["executor"] != "gemini-desktop" or stage["state"] != "in_flight":
            return
        root = Path(self.project_getter()).resolve()
        key = (goal_id, stage["stage_id"])
        expected_prompt = self._desktop_prompts.get(key, "")
        if not expected_prompt:
            try:
                expected_prompt, _ = self._desktop_prompt_for(root, goal_id, stage)
                self._desktop_prompts[key] = expected_prompt
            except Exception:
                expected_prompt = ""
        dialog = DesktopResultDialog(stage["title"], expected_prompt=expected_prompt, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            text = dialog.result_text()
            if text:
                self._desktop_prompts.pop(key, None)
                self._apply(lambda: self._controller().complete_dispatch(
                    goal_id, stage["stage_id"], stage["active_dispatch_id"],
                    ok=True, output=text, usage={"input_tokens": None, "output_tokens": None}),
                    "桌面结果已提交，等待人工验收；用量未知")

    def _finished(self):
        job = self.job
        self.job = None
        state = (job.result.get("stage") or {}).get("state")
        status = {"submitted": "已提交，等待人工验收", "cancelled": "阶段已取消", "failed": "执行失败"}
        if Path(self.project_getter()).resolve() == job.controller.project_root:
            self.status.setText(job.error or job.result.get("error") or status.get(state, "运行未获得派发权"))
            if job.result.get("acquired"):
                audit = stage_executors.load_context_audit(
                    job.controller.project_root, job.goal_id, job.stage_id,
                    job.result["dispatch_id"])
                if audit:
                    blocks = audit.get("block_ids") or []
                    self.status.setText(
                        f"{self.status.text()} · 归档来源 {len(blocks)} 块")
        else:
            self.status.clear()
        job.deleteLater()
        self.refresh_all()
        self._show_stage()

    def _accept(self):
        goal, stage = self._selection()
        if not stage or stage["state"] != "submitted":
            return
        paths, ok = QInputDialog.getMultiLineText(
            self, "验收产物", "逐行填写已核对的项目内产物路径", "\n".join(stage["expected_artifacts"]),
        )
        artifacts = [p.strip() for p in paths.splitlines() if p.strip()]
        if ok:
            if not artifacts:
                self.status.setText("请至少填写一个验收产物")
                return
            self._apply(lambda: self._controller().accept_stage(goal, stage["stage_id"], "user", artifacts),
                        "阶段已验收")

    def _reject(self):
        goal, stage = self._selection()
        if not stage or stage["state"] != "submitted":
            return
        reason, ok = QInputDialog.getMultiLineText(self, "退回阶段", "退回原因")
        if ok:
            self._apply(lambda: self._controller().reject_stage(
                goal, stage["stage_id"], stage["active_dispatch_id"], "user", reason), "阶段已退回")

    def _cancel(self):
        goal, stage = self._selection()
        if not stage:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "取消阶段", "取消原因")
        if ok:
            controller = self._controller()
            def cancel():
                result = controller.cancel_stage(goal, stage["stage_id"], reason)
                job = self.job
                if (job is not None and job.controller.project_root == controller.project_root
                        and (job.goal_id, job.stage_id) == (goal, stage["stage_id"])):
                    job.cancel_event.set()
                return result

            self._apply(cancel, "阶段已取消")

    def _recover(self):
        self._apply(lambda: self._controller().recover_after_restart(), "已检查；未知运行需要手工确认")

    def _requeue(self):
        goal, stage = self._selection()
        note, ok = QInputDialog.getMultiLineText(self, "确认重新入队", "说明如何确认此前运行已结束")
        if stage and ok:
            self._apply(lambda: self._controller().requeue_from_recovery(goal, stage["stage_id"], note),
                        "已重新入队，可手工运行")

    def _reverify(self):
        goal, stage = self._selection()
        if stage:
            self._apply(lambda: self._controller().reverify_and_unlock(goal, stage["stage_id"]), "交接校验通过")
