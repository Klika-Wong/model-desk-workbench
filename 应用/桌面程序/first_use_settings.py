"""Owner-facing first-use dialog, bound to the project active when opened."""
import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFrame, QScrollArea,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QComboBox, QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

import first_use
from project_connector import Exchange
from shared_memory import import_selected
from workbuddy_model_row import WorkBuddyModelRow
from interface_language import english, translate_widgets
from first_use_widgets import ElidedLabel, program_card, settings_style


def row(layout, *widgets):
    line = QHBoxLayout()
    for widget in widgets:
        line.addWidget(widget)
    layout.addLayout(line)


def open_settings(window):
    existing = window.findChild(FirstUseDialog)
    if existing is not None and existing.isVisible():
        existing.raise_()
        existing.activateWindow()
        return
    service = window.server.app.state.service
    dialog = FirstUseDialog(window, service.context()["store"])
    dialog.open()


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
        light = getattr(window, "workbench_theme", "dark") == "light"
        self.setStyleSheet(settings_style(light))
        screen = window.screen().availableGeometry()
        self.resize(min(720, int(screen.width() * .88)), min(520, int(screen.height() * .88)))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        path = ElidedLabel(str(self.project), middle=True, copy_label="复制完整路径")
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.navigation = QListWidget()
        self.navigation.setObjectName("SettingsNav")
        self.navigation.setAccessibleName("设置分类")
        self.navigation.setFixedWidth(144)
        body.addWidget(self.navigation)
        self.tabs = QStackedWidget()
        body.addWidget(self.tabs, 1)
        layout.addLayout(body, 1)
        self.navigation.currentRowChanged.connect(self.tabs.setCurrentIndex)
        guide = self.tab("首次使用")
        project_line = QHBoxLayout()
        project_line.addWidget(QLabel("当前接入项目"))
        project_line.addWidget(path, 1)
        guide.addLayout(project_line)
        program_title = QLabel("本机程序")
        program_title.setObjectName("SectionTitle")
        guide.addWidget(program_title)
        self.programs = QScrollArea()
        self.programs.setObjectName("ProgramScroll")
        self.programs.setFrameShape(QFrame.Shape.NoFrame)
        self.programs.setWidgetResizable(True)
        self.programs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        stack = QWidget()
        stack.setObjectName("ProgramStack")
        self.program_list = QVBoxLayout(stack)
        self.program_list.setContentsMargins(0, 0, 4, 0)
        self.program_list.setSpacing(5)
        self.program_list.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.workbuddy_row = WorkBuddyModelRow()
        self.program_list.addWidget(self.workbuddy_row)
        self.programs.setWidget(stack)
        guide.addWidget(self.programs, 3)
        self.finished.connect(self.workbuddy_row.stop)
        prompt_title = QLabel("接入指令")
        prompt_title.setObjectName("SectionTitle")
        guide.addWidget(prompt_title)
        self.prompt = QPlainTextEdit()
        self.prompt.setReadOnly(True)
        self.prompt.setAccessibleName('交给本机 AI 的项目接入指令')
        guide.addWidget(self.prompt, 1)
        self.copy = QPushButton("复制给我的 AI")
        self.copy.setObjectName("CopySetup")
        self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.prompt.toPlainText()))
        self.copy.setEnabled(False)
        refresh = QPushButton("重新发现并检查接入回执")
        refresh.clicked.connect(self.scan)
        other = QPushButton("登记其他 AI")
        other.clicked.connect(self.add_tool)
        row(guide, self.copy, refresh)
        self.reads = ElidedLabel()
        guide.addWidget(self.reads)
        connections = self.tab("登记与连接")
        tools_title = QLabel("执行程序")
        tools_title.setObjectName("SectionTitle")
        connections.addWidget(tools_title)
        connections.addWidget(other, 0, Qt.AlignmentFlag.AlignLeft)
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
        links = QVBoxLayout()
        links.addWidget(network_link)
        network_title = QLabel("本机网络与诊断")
        network_title.setObjectName("SectionTitle")
        connections.addSpacing(12)
        connections.addWidget(network_title)
        connections.addLayout(links)
        connections.addStretch()
        if getattr(window, "connection_settings", None):
            diagnostics = QPushButton("本机连接检测与最近报错")
            def open_diagnostics():
                self.accept()
                window.connection_settings.show()
            diagnostics.clicked.connect(open_diagnostics)
            links.addWidget(diagnostics)
        links.addStretch()
        reader = getattr(window, "reading_size", None)
        if reader is not None:
            self.add_reading_settings(reader, light)
        if getattr(window, "server", None) is not None:
            from history_settings import HistorySettings
            self.history_settings = HistorySettings(window.server.app.state.service, self.project)
            self.tab("历史与缓存").addWidget(self.history_settings)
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
        footer = QHBoxLayout()
        footer.addWidget(self.status, 1)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        footer.addStretch()
        footer.addWidget(close)
        layout.addLayout(footer)
        self.tabs.currentChanged.connect(lambda index: self.status.setVisible(index in (0, 2)))
        self.navigation.setCurrentRow(0)
        self.finished_job.connect(self.complete, Qt.ConnectionType.QueuedConnection)
        for label in self.findChildren(QLabel):
            if type(label) is QLabel and len(label.text()) > 16:
                label.setWordWrap(True)
        self.reader = reader
        self.notice = None
        self.read_receipts = None
        if reader is not None:
            reader.appearance_changed.connect(self.refresh_display)
            self.refresh_display()
        self.scan()

    def refresh_display(self):
        reader = self.reader
        translate_widgets(self, reader.language)
        self.workbuddy_row.set_language(reader.language)
        self.render_inventory_labels()
        if self.notice is not None:
            self.show_notice(*self.notice)
        if hasattr(self, "history_settings"):
            self.history_settings.set_language(reader.language)
        self.update_sample(reader.value)

    def text(self, phrase):
        return english().get(phrase, phrase) if self.reader and self.reader.language == "en" else phrase

    def show_notice(self, template, fields=None, suffix=""):
        self.notice = template, fields, suffix
        message = self.text(template)
        self.status.setText((message.format(**fields) if fields else message) + suffix)

    def render_inventory_labels(self):
        for i in range(self.sources.count()):
            item = self.sources.item(i)
            client, scope, location = item.data(int(Qt.ItemDataRole.UserRole) + 1)
            item.setText(f"{client}  ·  {self.text(scope)}  ·  {location}")
        if self.read_receipts is not None:
            separator = "; " if self.reader and self.reader.language == "en" else "；"
            records = separator.join(f"{name} · {record['at']}" for name, record in self.read_receipts.items())
            self.reads.set_value(self.text("项目记忆读取回执：") + (records or self.text("尚未收到客户端回执")))

    def add_reading_settings(self, reader, light):
        from display_preferences import DEFAULT, SIZES, available_fonts
        panel = self.tab("显示与语言")
        form = QFormLayout()
        panel.addLayout(form)
        language = QComboBox()
        language.setObjectName("uiLanguage")
        language.addItem("简体中文", "zh-CN")
        language.addItem("English", "en")
        language.setCurrentIndex(language.findData(reader.language))
        language.currentIndexChanged.connect(lambda i: reader.set_language(language.itemData(i)))
        form.addRow("界面语言", language)
        choices = {}
        for role, label in (("cjk", "中文字体"), ("latin", "英文字体")):
            combo = QComboBox()
            combo.setObjectName(role + "Font")
            combo.addItem("系统默认", "")
            for name in available_fonts(role):
                combo.addItem(name, name)
            combo.setCurrentIndex(combo.findData(reader.fonts[role]))
            combo.currentIndexChanged.connect(lambda i, r=role, c=combo: reader.set_font(r, c.itemData(i)))
            form.addRow(label, combo)
            choices[role] = combo
        restore = QPushButton("恢复默认字体")
        def reset_fonts():
            for combo in choices.values():
                combo.setCurrentIndex(0)
        restore.clicked.connect(reset_fonts)
        form.addRow("", restore)
        from sys import platform
        if platform == "win32":
            from PySide6.QtWidgets import QCheckBox
            from display_preferences import LOW_MEMORY_KEY, low_memory_rendering
            low_memory = QCheckBox("低内存绘制（重启后生效）")
            low_memory.setObjectName("lowMemoryRendering")
            low_memory.setChecked(low_memory_rendering(reader.preferences))
            low_memory.toggled.connect(lambda enabled: reader.preferences.setValue(LOW_MEMORY_KEY, enabled))
            form.addRow(low_memory)
            hint = QLabel("减少常驻内存，动画可能占用更多 CPU。")
            hint.setWordWrap(True)
            form.addRow(hint)
        title = QLabel("正文字号")
        title.setObjectName("SectionTitle")
        panel.addWidget(title)
        sizes = QComboBox()
        sizes.setAccessibleName("正文字号")
        for size in SIZES:
            sizes.addItem(f"{size} px" + ("（默认）" if size == DEFAULT else ""), size)
        reset = QPushButton("恢复默认字号")
        reset.clicked.connect(lambda: reader.set(DEFAULT))
        row(panel, sizes, reset)
        sample = QLabel("项目决定 · Project decisions · 0123456789")
        sample.setWordWrap(True)
        sample.setAccessibleName("字号预览")
        panel.addSpacing(8)
        panel.addWidget(sample)
        note = QLabel("字号应用于所有项目，关闭后自动保留。主界面可用 Ctrl + 加号、Ctrl + 减号调节，Ctrl + 0 恢复默认。")
        note.setWordWrap(True)
        panel.addWidget(note)
        panel.addStretch()

        def update(size):
            sizes.blockSignals(True)
            sizes.setCurrentIndex(sizes.findData(size))
            sizes.blockSignals(False)
            reset.setEnabled(size != DEFAULT)
            self.setStyleSheet(settings_style(light, size))
            families = [reader.fonts["latin"] or "Segoe UI", reader.fonts["cjk"] or "Microsoft YaHei UI"]
            family_css = ", ".join("'" + name + "'" for name in families)
            if any(reader.fonts.values()):
                self.setStyleSheet(settings_style(light, size) + " QWidget {font-family: " + family_css + ";}")
            sample.setStyleSheet(f"font-family: {family_css}; font-size: {size}px;")
            restore.setEnabled(any(reader.fonts.values()))
            self.navigation.ensurePolished()
            text_width = max(self.navigation.fontMetrics().horizontalAdvance(self.navigation.item(i).text())
                             for i in range(self.navigation.count()))
            self.navigation.setFixedWidth(max(144, text_width + 45))
        self.update_sample = update

        sizes.currentIndexChanged.connect(lambda index: reader.set(sizes.itemData(index)))
        reader.changed.connect(update)
        update(reader.value)

    def open_feedback(self, address):
        if QDesktopServices.openUrl(QUrl(address)):
            self.feedback_result.setText("已请求在默认浏览器中打开。")
        else:
            QApplication.clipboard().setText(address)
            self.feedback_result.setText("链接已复制，可粘贴到浏览器中打开。\n" + address)

    def tab(self, label):
        page = QWidget()
        page.setObjectName('SettingsPage')
        self.tabs.addWidget(page)
        self.navigation.addItem(label)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(7)
        return layout

    def run(self, description, fn, done):
        for index in (0, 1, 2):
            self.tabs.widget(index).setEnabled(False)
        self.show_notice(description)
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
        for index in (0, 1, 2):
            self.tabs.widget(index).setEnabled(True)
        if isinstance(result, Exception):
            self.show_notice("操作失败：", suffix=self.text(str(result)))
        else:
            done(result)
        if self.reader is not None:
            self.refresh_display()

    def scan(self):
        def read():
            report = first_use.inventory(self.project)
            report["reads"] = Exchange(self.project).memory_reads()
            return report
        self.run("正在查找程序与记忆文件…", read, self.display)

    def display(self, report):
        while self.program_list.count() > 1:
            item = self.program_list.takeAt(1)
            widget = item.widget()
            widget.hide()
            widget.deleteLater()
        self.sources.clear()
        programs = report["programs"]
        for name, path in programs.items():
            if name == "WorkBuddy":
                self.workbuddy_row.availability.setText("已发现" if path else "未发现")
                self.workbuddy_row.setToolTip(path or "未发现程序")
            else:
                self.program_list.addWidget(program_card(name, path))
        for item in report["custom"].values():
            self.program_list.addWidget(program_card(item["name"], item["executable"] or item["folder"], registered=True))
        names = [name for name, path in programs.items() if path] + [r["name"] for r in report["custom"].values()]
        self.prompt.setPlainText(first_use.guidance(self.project, names))
        self.copy.setEnabled(True)
        for src in report["sources"]:
            item = QListWidgetItem(self.sources)
            item.setData(int(Qt.ItemDataRole.UserRole) + 1, [src["client"], src["scope"], src["location"]])
            item.setData(Qt.ItemDataRole.UserRole, src["path"])
            item.setCheckState(Qt.CheckState.Unchecked)
        self.read_receipts = report["reads"]
        self.render_inventory_labels()
        self.show_notice("发现 {count} 个记忆来源。", {"count": len(report["sources"])})

    def ingest(self):
        selected = [item.data(Qt.ItemDataRole.UserRole) for i in range(self.sources.count())
                    if (item := self.sources.item(i)).checkState() == Qt.CheckState.Checked]
        if not selected:
            self.show_notice("请先勾选要导入的文件。")
            return
        def done(r):
            self.show_notice("新增 {added} · 更新 {updated} · 重复 {duplicate} · 待确认 {review}", r,
                             "".join(f"\n{e['path']}：{self.text(e['reason'])}" for e in r["errors"]))
        self.run("正在导入所选文件…", lambda: import_selected(self.store, selected, owner_sources=True), done)

    def add_tool(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("登记其他 AI")
        form = QFormLayout(dialog)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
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
        if self.reader is not None:
            translate_widgets(dialog, self.reader.language)
        if dialog.exec():
            try:
                first_use.register(self.project, name.text(), exe.text().strip(), folder.text().strip())
                self.scan()
            except (ValueError, OSError) as exc:
                self.show_notice(str(exc))
