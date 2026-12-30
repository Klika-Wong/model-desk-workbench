"""One operation per explicit desktop confirmation. Never expose grants to web clients."""
from pathlib import Path
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QWidget)


class NativePanel(QWidget):
    finished = Signal(object)

    def __init__(self, service, project):
        super().__init__()
        self.service = service
        self.project = Path(project).resolve()
        form = self.form = QFormLayout(self)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.source = QComboBox()
        for name, key in (("Codex", "codex"), ("WorkBuddy", "workbuddy"),
                          ("Antigravity CLI", "antigravity-cli"),
                          ("Antigravity Desktop", "antigravity-desktop")):
            self.source.addItem(name, key)
        form.addRow("客户端", self.source)
        self.session, self.group, self.task = QLineEdit(), QLineEdit(), QLineEdit()
        for label, box in (("会话 ID", self.session), ("分组 ID", self.group), ("任务 ID", self.task)):
            box.setMaxLength(200)
            box.textChanged.connect(self.clear_result)
            form.addRow(label, box)
        self.archived = QCheckBox("指定已归档会话")
        form.addRow(self.archived)
        self.action = QComboBox()
        form.addRow("操作", self.action)
        self.start = QSpinBox()
        self.start.setRange(0, 3999)
        form.addRow("起始轮次（从 0 开始）", self.start)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        self.run = QPushButton("核对本次操作…")
        form.addRow(self.run)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setAccessibleName("原生会话核验结果")
        form.addRow(self.result)
        self.source.currentIndexChanged.connect(self.change_source)
        self.archived.toggled.connect(self.change_source)
        self.action.currentIndexChanged.connect(self.clear_result)
        self.start.valueChanged.connect(self.clear_result)
        self.run.clicked.connect(self.confirm)
        self.finished.connect(self.show_result, Qt.ConnectionType.QueuedConnection)
        self.change_source()

    def change_source(self):
        source = self.source.currentData()
        for box in (self.group, self.task):
            self.form.setRowVisible(box, source == "workbuddy")
        self.action.clear()
        self.action.addItem("核验分组" if source == "codex" else "核验归档状态", "check")
        self.action.addItem("回读公开问答（最多 20 轮）", "read")
        if source == "codex" and not self.archived.isChecked():
            self.action.addItem("创建或复用工作台分组并移入此会话", "sync")
        self.hint.setText("只核验此项目中的指定会话。分组同步会修改 Codex 分组，侧栏可见性另行核对。"
                          if source == "codex" else
                          "未连接宿主时请选择单条 JSON 导出回执。快照只代表导出时状态，不证明实时归档。")
        self.clear_result()

    def clear_result(self):
        self.result.clear()
        self.result.hide()
        self.form.setRowVisible(self.start, self.action.currentData() == "read")

    def confirm(self):
        self.clear_result()
        data = dict(project=str(self.project), source=self.source.currentData(),
                    session=self.session.text().strip(), archived=self.archived.isChecked(),
                    action=self.action.currentData())
        if data["source"] == "workbuddy":
            data.update(group=self.group.text().strip(), task=self.task.text().strip())
        if not all(data.get(k, True) for k in ("session", "group", "task")):
            self.show_result("请补齐对应的 ID。")
            return
        if data["action"] == "read":
            data["start"] = self.start.value()
        path = ""
        if data["source"] != "codex" and getattr(self.service, "native_sessions", None) is None:
            path, _ = QFileDialog.getOpenFileName(self, "选择本次核验的导出回执", "", "JSON (*.json)")
            if not path:
                return
        dialog = QMessageBox(self)
        dialog.setWindowTitle("仅授权本次操作")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(self.action.currentText() + "\n" + self.source.currentText() + " · " +
                       ("已归档" if data["archived"] else "活跃") + "\n" +
                       "\n".join(str(data[k]) for k in ("project", "session", "group", "task") if k in data)
                       + ("\n" + path if path else ""))
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return
        self.setEnabled(False)
        def worker():
            try:
                blob = None
                if path:
                    file = Path(path)
                    if not file.is_file() or file.is_symlink() or file.stat().st_size > 1024 * 1024:
                        raise ValueError
                    with file.open("rb") as stream:
                        blob = stream.read(1024 * 1024 + 1)
                reply = self.service.desktop_native(data, blob)
            except Exception:
                reply = "未核验。请检查回执、授权与当前项目。"
            try:
                self.finished.emit(reply)
            except RuntimeError:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def show_result(self, reply):
        self.setEnabled(True)
        if isinstance(reply, dict):
            if self.service.active_project != self.project:
                reply = "项目已切换，请重新核验。"
            else:
                labels = {"ok": "成功", "unknown": "未知", "unsupported": "不支持", "denied": "拒绝",
                          "unavailable": "不可用", "archived": "已归档", "active": "活跃",
                          "verified": "已核验", "pending_refresh": "待刷新", "visible": "可见",
                          "not_authorized": "未授权", "source_missing": "来源缺失",
                          "end_of_history": "没有后续轮次", "no_public_turns": "没有可展示的公开问答"}
                lines = ["导出快照（非实时）"] if reply.get("evidence") == "snapshot" else []
                for k, name in (("api","接口"), ("archive_state","状态"), ("member","分组成员"),
                                ("desktop","侧栏"), ("reason","原因"), ("next_start","下页起点")):
                    if reply.get(k) is not None:
                        lines.append(name + " · " + str(labels.get(reply[k], reply[k])))
                for item in reply.get("turns", []):
                    lines.append(f"第 {item['index']+1} 轮\n问 · {item['question']}\n答 · {item['answer']}")
                reply = "\n".join(lines)
        self.result.setPlainText(reply)
        self.result.show()
