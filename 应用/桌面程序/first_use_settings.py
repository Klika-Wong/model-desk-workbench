"""Owner-facing first-use dialog, bound to the project active when opened."""
import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

import first_use
from project_connector import Exchange
from shared_memory import import_selected
from workbuddy_model_row import WorkBuddyModelRow


def row(layout, *widgets):
    line = QHBoxLayout()
    for widget in widgets:
        line.addWidget(widget)
    layout.addLayout(line)


def install_settings(window):
    button = QPushButton("设置", window)
    window.statusBar().addPermanentWidget(button)

    def open_settings():
        service = window.server.app.state.service
        dialog = FirstUseDialog(window, service.context()["store"])
        dialog.open()
    button.clicked.connect(open_settings)


class FirstUseDialog(QDialog):
    finished_job = Signal(object, object)

    def __init__(self, window, store):
        super().__init__(window)
        self.store = store
        self.project = store.project
        self.setWindowTitle("工作台设置")
        font = QFont(self.font())
        font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", font.family()])
        self.setFont(font)
        if getattr(window, "workbench_theme", "dark") != "light":
            self.setStyleSheet("""
                QDialog, QTabWidget::pane, QTabWidget QWidget { background: #1a2027; color: #e5eaf0; }
                QTabBar::tab, QPushButton { background: #262e38; color: #e5eaf0; padding: 6px 12px; }
                QTabBar::tab:selected { border-bottom: 2px solid #78c9bc; }
                QPushButton:focus { border: 1px solid #78c9bc; }
                QPushButton:disabled { color: #89949e; }
                QLineEdit, QListWidget, QPlainTextEdit { background: #14191f; padding: 5px; }
            """)
        self.resize(780, 580)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        path = QLineEdit(str(self.project))
        path.setReadOnly(True)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        guide = self.tab("首次使用")
        guide.addWidget(QLabel("当前项目"))
        guide.addWidget(path)
        guide.addWidget(QLabel("1. 核对下列程序和当前项目。"))
        self.programs = QListWidget()
        guide.addWidget(self.programs)
        self.workbuddy_item = QListWidgetItem(self.programs)
        self.workbuddy_item.setData(Qt.ItemDataRole.AccessibleTextRole, "WorkBuddy 型号")
        self.workbuddy_row = WorkBuddyModelRow(self.workbuddy_item, self.programs)
        self.programs.setItemWidget(self.workbuddy_item, self.workbuddy_row)
        self.finished.connect(self.workbuddy_row.stop)
        guide.addWidget(QLabel("2. 复制配置指令，交给你平时使用的本机 AI 执行。"))
        self.prompt = QPlainTextEdit()
        self.prompt.setReadOnly(True)
        guide.addWidget(self.prompt)
        self.copy = QPushButton("复制给我的 AI")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.prompt.toPlainText()))
        self.copy.setEnabled(False)
        refresh = QPushButton("重新发现并检查接入回执")
        refresh.clicked.connect(self.scan)
        other = QPushButton("登记其他 AI")
        other.clicked.connect(self.add_tool)
        row(guide, self.copy, refresh, other)
        self.reads = QLabel()
        self.reads.setWordWrap(True)
        guide.addWidget(self.reads)
        memory = self.tab("记忆来源")
        memory_path = QLineEdit(str(self.project))
        memory_path.setReadOnly(True)
        memory.addWidget(QLabel("导入到当前项目"))
        memory.addWidget(memory_path)
        memory.addWidget(QLabel("选择要复制到当前项目的规则或记忆。导入后在「项目记忆 → 待确认」复核。"))
        self.sources = QListWidget()
        memory.addWidget(self.sources)
        self.import_button = QPushButton("导入所选文件")
        self.import_button.clicked.connect(self.ingest)
        memory.addWidget(self.import_button)
        network_link = QPushButton("前往全局用量与网关")
        def open_network():
            window.page.runJavaScript("window.dispatchEvent(new Event('workbench:gateway'))")
            self.accept()
            if getattr(window, "connection_settings", None):
                window.connection_settings.dialog.close()
        network_link.clicked.connect(open_network)
        guide.addWidget(network_link)
        if getattr(window, "connection_settings", None):
            diagnostics = QPushButton("本机连接检测与最近报错")
            def open_diagnostics():
                self.accept()
                window.connection_settings.show()
            diagnostics.clicked.connect(open_diagnostics)
            guide.addWidget(diagnostics)
        feedback = self.tab("关于与反馈")
        feedback.setSpacing(12)
        title = QLabel("Model Desk Workbench")
        title_font = QFont(font)
        title_font.setPointSize(16)
        title_font.setBold(True)
        title.setFont(title_font)
        feedback.addWidget(title)
        feedback.addWidget(QLabel("作者  ·  Klika-Wong"))
        feedback.addWidget(QLabel("反馈在 GitHub 公开。打开表单后可检查内容，再自行提交。"))
        repository = "https://github.com/Klika-Wong/model-desk-workbench"
        self.feedback_result = QLabel()
        self.feedback_result.setWordWrap(True)
        self.feedback_result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label, url in (
            ("报告 Bug", repository + "/issues/new?template=bug_report.yml"),
            ("提出修改建议", repository + "/issues/new?template=feature_request.yml"),
            ("查看已有反馈", repository + "/issues"),
            ("作者 GitHub 主页", "https://github.com/Klika-Wong"),
        ):
            link = QPushButton(label)
            link.setToolTip(url)
            link.clicked.connect(lambda checked=False, address=url: self.open_feedback(address))
            feedback.addWidget(link)
        feedback.addWidget(self.feedback_result)
        feedback.addStretch()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.tabs.currentChanged.connect(lambda index: self.status.setVisible(index in (0, 1)))
        self.finished_job.connect(self.complete, Qt.ConnectionType.QueuedConnection)
        self.scan()

    def open_feedback(self, address):
        if QDesktopServices.openUrl(QUrl(address)):
            self.feedback_result.setText("已请求在默认浏览器中打开。")
        else:
            QApplication.clipboard().setText(address)
            self.feedback_result.setText("链接已复制，可粘贴到浏览器中打开。\n" + address)

    def tab(self, label):
        page = QWidget()
        self.tabs.addTab(page, label)
        return QVBoxLayout(page)

    def run(self, description, fn, done):
        for index in (0, 1):
            self.tabs.widget(index).setEnabled(False)
        self.status.setText(description)
        def worker():
            try:
                result = fn()
            except Exception as exc:
                result = exc
            try:
                self.finished_job.emit(result, done)
            except RuntimeError:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def complete(self, result, done):
        for index in (0, 1):
            self.tabs.widget(index).setEnabled(True)
        if isinstance(result, Exception):
            self.status.setText("操作失败：" + str(result))
        else:
            done(result)

    def scan(self):
        def read():
            report = first_use.inventory(self.project)
            report["reads"] = Exchange(self.project).memory_reads()
            return report
        self.run("正在查找程序与记忆文件…", read, self.display)

    def display(self, report):
        while self.programs.count() > 1:
            self.programs.takeItem(1)
        self.sources.clear()
        programs = report["programs"]
        for name, path in programs.items():
            if name == "WorkBuddy":
                self.workbuddy_row.name.setText("WorkBuddy" if path else "WorkBuddy · 未发现程序")
                self.workbuddy_row.setToolTip(path or "未发现程序")
            else:
                self.programs.addItem(f"{name}  ·  {path or '未发现程序'}")
        for item in report["custom"].values():
            self.programs.addItem(f"{item['name']}  ·  手动登记  ·  {item['executable'] or item['folder']}")
        names = [name for name, path in programs.items() if path] + [r["name"] for r in report["custom"].values()]
        self.prompt.setPlainText(first_use.guidance(self.project, names))
        self.copy.setEnabled(True)
        for src in report["sources"]:
            item = QListWidgetItem(f"{src['client']}  ·  {src['scope']}  ·  {src['location']}", self.sources)
            item.setData(Qt.ItemDataRole.UserRole, src["path"])
            item.setCheckState(Qt.CheckState.Unchecked)
        self.reads.setText("3. 最近成功读取项目记忆：" + ("；".join(
            f"{name} · {record['at']}" for name, record in report["reads"].items()) or "尚未收到客户端回执"))
        self.status.setText(f"发现 {len(report['sources'])} 个记忆来源。")

    def ingest(self):
        selected = [item.data(Qt.ItemDataRole.UserRole) for i in range(self.sources.count())
                    if (item := self.sources.item(i)).checkState() == Qt.CheckState.Checked]
        if not selected:
            self.status.setText("请先勾选要导入的文件。")
            return
        def done(r):
            self.status.setText(f"新增 {r['added']} · 更新 {r['updated']} · 重复 {r['duplicate']} · 待确认 {r['review']}" +
                "".join(f"\n{e['path']}：{e['reason']}" for e in r["errors"]))
        self.run("正在导入所选文件…", lambda: import_selected(self.store, selected, owner_sources=True), done)

    def add_tool(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("登记其他 AI")
        form = QFormLayout(dialog)
        name, exe, folder = QLineEdit(), QLineEdit(), QLineEdit()
        form.addRow("名称", name)
        for label, field, directory in (("程序（可选）", exe, False), ("记忆目录（可选）", folder, True)):
            line = QHBoxLayout()
            line.addWidget(field)
            pick = QPushButton("浏览")
            def browse(checked=False, field=field, directory=directory):
                value = QFileDialog.getExistingDirectory(dialog, "选择记忆目录") if directory else QFileDialog.getOpenFileName(dialog, "选择程序")[0]
                if value:
                    field.setText(value)
            pick.clicked.connect(browse)
            line.addWidget(pick)
            form.addRow(label, line)
        form.addRow(QLabel("列出该目录第一层的 Markdown / MDC 文件。同名登记可更新位置。"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec():
            try:
                first_use.register(self.project, name.text(), exe.text().strip(), folder.text().strip())
                self.scan()
            except (ValueError, OSError) as exc:
                self.status.setText(str(exc))
