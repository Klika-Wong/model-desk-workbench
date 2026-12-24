"""Clean Flowing Memory Panel with modal Shared Pool import and seamless 1-click grant confirmation."""
from __future__ import annotations

import json
import copy
import uuid
import math
from pathlib import Path

from PySide6.QtCore import QSettings, QThread, Signal, Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsView, QGraphicsScene, QGraphicsRectItem, QGraphicsPathItem,
    QGraphicsSimpleTextItem, QGraphicsItem, QSplitter, QStackedWidget,
    QFormLayout, QInputDialog, QColorDialog, QDialogButtonBox,
    QComboBox,
    QFileDialog,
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
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from memory_flow import MemoryFlow
from context_archive import ContextArchive
import pool_import


# QSettings key remembering the last user-chosen real shared-pool directory.
POOL_DIR_SETTINGS_KEY = "shared_pool/last_dir"


def _is_dark() -> bool:
    app = QApplication.instance()
    if app is not None:
        prop = app.property("wb_theme")
        if isinstance(prop, str) and prop:
            return prop.lower() == "dark"
    val = QSettings("PersonalWorkbench", "DesktopV5").value("theme", "light")
    return str(val or "light").lower() == "dark"


class MemoryQueryJob(QThread):
    loaded = Signal(object, object)

    def __init__(self, project, stage, query, parent=None):
        super().__init__(parent)
        self.project, self.stage, self.query = project, stage, query

    def run(self):
        try:
            result = MemoryFlow(self.project).query(stage=self.stage, q=self.query, limit=100)
            self.loaded.emit(result["entries"], None)
        except Exception as exc:
            self.loaded.emit([], str(exc))


class MemoryCleanPanel(QWidget):
    """Nested architecture canvas and four-stage memory list with shared import."""

    def __init__(self, project_getter, parent=None):
        super().__init__(parent)
        self.project_getter = project_getter
        self.current_stage: str | None = "active"
        self._query_generation = 0
        self._query_job = None
        self._canvas_project = None
        self._entries = {}
        self._detail_id = None
        self._layout_read_error = False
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
        context_btn = QPushButton("上下文档案…")
        context_btn.setObjectName("context_archive_btn")
        context_btn.clicked.connect(self._open_context_archive)
        top.addWidget(context_btn)
        lay.addLayout(top)

        # Compact context-archive status bar (counts + chars; token quality unknown).
        self.context_status = QLabel("上下文档案：未读取")
        self.context_status.setObjectName("context_status_bar")
        self.context_status.setWordWrap(True)
        lay.addWidget(self.context_status)

        # Clean list card
        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(14, 14, 14, 14)
        c_lay.setSpacing(10)

        self.mem_list = QListWidget()
        self._build_canvas_workspace(c_lay)

        # Quick add & actions row (only shown in list view to keep canvas uncluttered)
        self.entry_actions_bar = QWidget()
        foot = QHBoxLayout(self.entry_actions_bar)
        foot.setContentsMargins(0, 4, 0, 0)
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
        c_lay.addWidget(self.entry_actions_bar)
        self.entry_actions_bar.setVisible(False)

        lay.addWidget(card, 1)
        self._set_stage("active")

    def _build_canvas_workspace(self, layout):
        switch_bar = QWidget()
        switch_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        switch = QHBoxLayout(switch_bar)
        switch.setContentsMargins(0, 0, 0, 0)
        switch.setSpacing(6)
        self.views = QStackedWidget()
        self._view_btns = []
        for index, title in enumerate(("套娃架构画布", "记忆条目")):
            button = QPushButton(title)
            button.setObjectName("CompactBtn")
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda _c=False, i=index: self._switch_memory_view(i))
            switch.addWidget(button)
            self._view_btns.append(button)
        switch.addStretch()
        layout.addWidget(switch_bar, 0)
        graph = QWidget()
        graph_layout = QVBoxLayout(graph)
        graph_layout.setContentsMargins(0, 0, 0, 0)
        graph_layout.setSpacing(6)
        toolbar_bar = QWidget()
        toolbar_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        toolbar = QHBoxLayout(toolbar_bar)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(4)
        self.canvas = MemoryCanvas()
        self.canvas.setMinimumHeight(400)
        actions = [("选择(V)", lambda: self.canvas.set_mode('select')),
                   ("抓手(H)", lambda: self.canvas.set_mode('hand')),
                   ("连线", lambda: self.canvas.set_mode('connect')),
                   ("＋文件夹", lambda: self.canvas.add_node(True)),
                   ("＋卡片", lambda: self.canvas.add_node(False)),
                   ("−", lambda: self.canvas.zoom(1/1.2)),
                   ("100%", lambda: self.canvas.zoom(1/self.canvas.transform().m11())),
                   ("＋", lambda: self.canvas.zoom(1.2)),
                   ("适配", self.canvas.fit),
                   ("自动包裹", self.canvas.auto_wrap),
                   ("撤销", self.canvas.history),
                   ("重做", lambda: self.canvas.history(True))]
        for title, callback in actions:
            button = QPushButton(title)
            button.setObjectName("CompactBtn")
            button.clicked.connect(lambda _c=False, cb=callback: cb())
            toolbar.addWidget(button)
        self.canvas.zoom_label = QLabel('100%')
        self.canvas.zoom_label.setObjectName("Muted")
        toolbar.addWidget(self.canvas.zoom_label)
        toolbar.addStretch()
        graph_layout.addWidget(toolbar_bar, 0)
        graph_layout.addWidget(self.canvas, 1)
        self.canvas_status = QLabel('画布只保存布局与说明；共享池导入为复制。')
        self.canvas_status.setWordWrap(True)
        graph_layout.addWidget(self.canvas_status)
        self.views.addWidget(graph)
        self.views.addWidget(self.mem_list)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.views)
        self.details = QFrame()
        self.details.setMinimumWidth(250)
        detail_layout = QVBoxLayout(self.details)
        heading = QHBoxLayout()
        heading.addWidget(QLabel('节点详情'), 1)
        close = QPushButton('收起 ›')
        close.clicked.connect(self._hide_details)
        heading.addWidget(close)
        detail_layout.addLayout(heading)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.detail_fields = {}
        for key, title in [('name', '节点名称'), ('path', '文件路径 / 链接'),
                           ('purpose', '用途说明'), ('role', '负责角色')]:
            field = QLineEdit()
            form.addRow(title, field)
            self.detail_fields[key] = field
        self.detail_parent = QComboBox()
        form.addRow('所属套娃容器', self.detail_parent)
        self.detail_access = QComboBox()
        self.detail_access.addItems(['可读写', '只读', '需单次授权'])
        form.addRow('访问权限（画布标注）', self.detail_access)
        detail_layout.addLayout(form)
        hint = QLabel('此处编辑节点说明，不改写记忆正文、移动实际文件或更改系统权限。')
        hint.setWordWrap(True)
        detail_layout.addWidget(hint)
        save = QPushButton('保存节点详情')
        save.clicked.connect(self._save_details)
        detail_layout.addWidget(save)
        detail_layout.addStretch()
        self.splitter.addWidget(self.details)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        row = QHBoxLayout()
        row.addWidget(self.splitter, 1)
        self.detail_rail = QPushButton('‹\n节\n点\n详\n情')
        self.detail_rail.setFixedWidth(28)
        self.detail_rail.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.detail_rail.clicked.connect(self._show_details)
        row.addWidget(self.detail_rail)
        layout.addLayout(row, 1)
        self.details.hide()
        self.canvas.node_selected.connect(self._select_node)
        self.canvas.changed.connect(self._save_canvas)
        self.mem_list.currentItemChanged.connect(self._list_selected)

    def _switch_memory_view(self, index: int) -> None:
        self.views.setCurrentIndex(index)
        for i, btn in enumerate(self._view_btns):
            btn.setChecked(i == index)
        self.entry_actions_bar.setVisible(index == 1)

    def _open_context_archive(self) -> None:
        project = self.project_getter()
        archive = ContextArchive(project)
        dialog = QDialog(self)
        dialog.setWindowTitle("上下文档案 · 分层摘要与原文回溯")
        dialog.setObjectName("context_archive_dialog")
        dialog.resize(720, 560)
        layout = QVBoxLayout(dialog)

        # Scope filter row: optional task/session, bound to the current project.
        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("任务 ID："))
        task_edit = QLineEdit()
        task_edit.setObjectName("context_task_edit")
        task_edit.setPlaceholderText("可选 · 留空为全部")
        task_edit.setClearButtonEnabled(True)
        scope_row.addWidget(task_edit)
        scope_row.addWidget(QLabel("会话 ID："))
        session_edit = QLineEdit()
        session_edit.setObjectName("context_session_edit")
        session_edit.setPlaceholderText("可选 · 留空为全部")
        session_edit.setClearButtonEnabled(True)
        scope_row.addWidget(session_edit)
        layout.addLayout(scope_row)

        # Compact status strip: tier 0-3 counts, total chars, unknown token quality.
        status_lbl = QLabel("档案状态：读取中…")
        status_lbl.setObjectName("context_status_strip")
        status_lbl.setWordWrap(True)
        layout.addWidget(status_lbl)

        def scoped():
            task = task_edit.text().strip() or None
            session = session_edit.text().strip() or None
            return task, session

        def refresh_status():
            try:
                task, session = scoped()
                st = archive.status(task, session)
                counts = st["tier_counts"]
                status_lbl.setText(
                    f"档案状态 · T0={counts[0]} T1={counts[1]} T2={counts[2]} T3={counts[3]} · "
                    f"共 {st['total_blocks']} 块 / {st['total_chars']} 字符 · "
                    f"Token 口径=未知（字符数不是原生 Token，不自动调用模型）"
                )
                return st
            except Exception as exc:
                status_lbl.setText(f"档案状态读取失败：{exc}")
                return None

        query = QLineEdit()
        query.setObjectName("context_query_edit")
        query.setPlaceholderText("搜索压缩摘要或原文…")
        matches = QListWidget()
        matches.setObjectName("context_matches")
        matches.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        detail = QPlainTextEdit()
        detail.setObjectName("context_detail")
        detail.setReadOnly(True)
        feedback = QLabel("提示：展开只读取已保存原文，不会修改 OpenCode 实时会话。")
        feedback.setObjectName("context_feedback")
        feedback.setWordWrap(True)
        layout.addWidget(query)
        layout.addWidget(matches, 1)
        layout.addWidget(detail, 2)
        layout.addWidget(feedback)

        def search():
            matches.clear()
            detail.clear()
            refresh_status()
            if not query.text().strip():
                feedback.setText("请输入关键词后搜索；可按任务/会话 ID 缩小范围。")
                return
            try:
                task, session = scoped()
                found = archive.search(query.text().strip(), task_id=task, session_id=session)
                for block in found:
                    item = QListWidgetItem(f"T{block['tier']} · {block['content'][:90]}")
                    item.setData(Qt.ItemDataRole.UserRole, block['id'])
                    matches.addItem(item)
                feedback.setText(f"搜索命中 {len(found)} 块（只读检索；未改动任何实时会话）。")
            except Exception as exc:
                detail.setPlainText(f"搜索失败：{exc}")
                feedback.setText(f"搜索失败：{exc}")

        def show(item):
            try:
                task, session = scoped()
                block = archive.expand(
                    item.data(Qt.ItemDataRole.UserRole), recursive=True,
                    task_id=task, session_id=session,
                )
                detail.setPlainText(json.dumps(block, ensure_ascii=False, indent=2))
                feedback.setText("已按 ID 逐字展开原文与其来源块；仅读取归档，OpenCode 实时会话未被修改。")
            except Exception as exc:
                detail.setPlainText(f"展开失败：{exc}")
                feedback.setText(f"展开失败：{exc}")

        def compress():
            selected = [it.data(Qt.ItemDataRole.UserRole) for it in matches.selectedItems()]
            if not selected:
                feedback.setText("请先选中至少一个搜索结果，再压缩为摘要。")
                return
            summary, ok = QInputDialog.getText(
                dialog, "压缩为分层摘要", "输入摘要（调用方提供，本工具不自动生成）："
            )
            if not ok or not summary.strip():
                feedback.setText("已取消压缩：摘要不能为空。")
                return
            try:
                task, session = scoped()
                result = archive.compress(list(selected), summary.strip(), task_id=task, session_id=session)
                refresh_status()
                feedback.setText(
                    f"已在归档新增 T{result['tier']} 摘要块（保留来源 ID，可逐字回溯）；"
                    "这不等于修改了 OpenCode 实时会话。"
                )
            except Exception as exc:
                feedback.setText(f"压缩失败：{exc}")

        act_row = QHBoxLayout()
        search_btn = QPushButton("搜索")
        search_btn.setObjectName("context_search_btn")
        search_btn.clicked.connect(search)
        compress_btn = QPushButton("压缩选中为摘要")
        compress_btn.setObjectName("context_compress_btn")
        compress_btn.clicked.connect(compress)
        act_row.addWidget(search_btn)
        act_row.addWidget(compress_btn)
        act_row.addStretch()
        layout.addLayout(act_row)

        query.returnPressed.connect(search)
        matches.itemClicked.connect(show)
        task_edit.textChanged.connect(refresh_status)
        session_edit.textChanged.connect(refresh_status)
        refresh_status()
        dialog.exec()

    def _refresh_context_status(self) -> None:
        """Refresh the memory page's compact archive status strip."""
        try:
            st = ContextArchive(self.project_getter()).status()
            counts = st["tier_counts"]
            self.context_status.setText(
                f"上下文档案 · T0={counts[0]} T1={counts[1]} T2={counts[2]} T3={counts[3]} · "
                f"共 {st['total_blocks']} 块 / {st['total_chars']} 字符 · Token 口径=未知"
            )
        except Exception as exc:
            self.context_status.setText(f"上下文档案状态读取失败：{exc}")

    def _hide_details(self):
        self.details.hide()
        self.detail_rail.show()

    def _show_details(self):
        if not self._detail_id and self.canvas.nodes:
            self._select_node('project')
            return
        self.details.show()
        self.detail_rail.hide()
        self.splitter.setSizes([max(300, self.width()-340), 300])

    def _list_selected(self, current, previous):
        entry = current.data(Qt.ItemDataRole.UserRole) if current else None
        if isinstance(entry, dict):
            self._select_node('memory:' + str(entry['id']))

    def _select_node(self, node_id):
        node = self.canvas.nodes.get(node_id)
        if not node:
            return
        self._detail_id = node_id
        for key, field in self.detail_fields.items():
            field.setText(node.data.get(key, ''))
        self.detail_parent.clear()
        self.detail_parent.addItem('顶层画布', None)
        for candidate in self.canvas.nodes.values():
            if candidate.data['folder'] and not candidate.data.get('isolated') and not self.canvas.is_descendant(candidate, node):
                self.detail_parent.addItem(candidate.data['name'], candidate.data['id'])
        self.detail_parent.setCurrentIndex(max(0, self.detail_parent.findData(node.data.get('parent'))))
        self.detail_parent.setEnabled(node_id not in ('project', 'shared'))
        self.detail_access.setCurrentText(node.data.get('access', '可读写'))
        entry_id = node.data.get('entry_id')
        if entry_id:
            self.mem_list.blockSignals(True)
            for i in range(self.mem_list.count()):
                item = self.mem_list.item(i)
                entry = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(entry, dict) and str(entry['id']) == entry_id:
                    self.mem_list.setCurrentItem(item)
                    break
            self.mem_list.blockSignals(False)
        else:
            self.mem_list.setCurrentRow(-1)
        self._show_details()

    def _save_details(self):
        node = self.canvas.nodes.get(self._detail_id)
        if not node or not self._same_project():
            return
        values = {key: field.text().strip() for key, field in self.detail_fields.items()}
        if not values['name']:
            QMessageBox.warning(self, '节点详情', '节点名称不能为空。')
            return
        values['access'] = self.detail_access.currentText()
        parent_id = self.detail_parent.currentData() if self.detail_parent.isEnabled() else node.data.get('parent')
        if all(node.data.get(k, '') == v for k, v in values.items()) and parent_id == node.data.get('parent'):
            return
        try:
            if node.data.get('kind') in ('agreement', 'decision', 'preference') or node.data.get('access') == '需单次授权' or values['access'] == '需单次授权':
                answer = QMessageBox.question(self, '单次授权确认', '此节点受保护。是否授权本次修改？授权有效期 60 秒，用完即失效。')
                if answer != QMessageBox.StandardButton.Yes:
                    return
                mf = MemoryFlow(self._canvas_project)
                target = 'canvas:' + node.data['id']
                grant = mf.issue_grant(target, ttl_seconds=60)
                mf.consume_grant(grant['token'], target)
            self.canvas.before = self.canvas.snapshot()
            node.data.update(values)
            parent = self.canvas.nodes.get(parent_id)
            if parent is not node.parentItem():
                pos = node.scenePos()
                node.setParentItem(parent)
                node.setPos(parent.mapFromScene(pos) if parent else pos)
            node.update()
            self.canvas.apply_visibility()
            self.canvas.commit()
        except Exception as exc:
            QMessageBox.warning(self, '保存失败', str(exc))

    def _same_project(self):
        return self._canvas_project == str(Path(self.project_getter()).resolve())

    @staticmethod
    def _default_layout(project):
        def node(key, name, parent, x, y, w, h, folder=True, **extra):
            return dict(id=key, name=name, parent=parent, x=x, y=y, w=w, h=h,
                        folder=folder, path=name, purpose='', role='主脑', access='可读写', **extra)
        return {'version': 1, 'nodes': [
            node('project', Path(project).name, None, 0, 0, 870, 610),
            node('workbench', '.workbench/', 'project', 24, 90, 290, 240),
            node('memory', '.workbench-memory/', 'project', 340, 90, 500, 480),
            node('events', 'events/', 'memory', 20, 90, 220, 110, False),
            node('shared', '共享池 shared/', None, 930, 0, 290, 250, isolated=True),
        ], 'edges': []}

    @staticmethod
    def _validate_layout(document):
        if not isinstance(document, dict) or document.get('version') != 1:
            raise ValueError('不支持的画布配置版本')
        nodes, edges = document.get('nodes'), document.get('edges')
        if not isinstance(nodes, list) or not isinstance(edges, list) or len(nodes) > 5000 or len(edges) > 10000:
            raise ValueError('画布节点或连线格式无效')
        indexed = {}
        for node in nodes:
            if not isinstance(node, dict) or not isinstance(node.get('id'), str) or node['id'] in indexed:
                raise ValueError('节点标识无效或重复')
            if not isinstance(node.get('folder'), bool) or not isinstance(node.get('name'), str):
                raise ValueError('节点类型或名称无效')
            for key in ('x', 'y', 'w', 'h'):
                value = node.get(key)
                if not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 1000000:
                    raise ValueError('节点坐标无效')
            if node['w'] < 100 or node['h'] < 42:
                raise ValueError('节点尺寸无效')
            for key in ('path', 'purpose', 'role', 'access', 'kind', 'entry_id'):
                if key in node and not isinstance(node[key], str):
                    raise ValueError('节点说明格式无效')
            indexed[node['id']] = node
        for node in nodes:
            seen = {node['id']}
            parent = node.get('parent')
            while parent is not None:
                if parent not in indexed or parent in seen or not indexed[parent]['folder']:
                    raise ValueError('父子容器关系无效')
                seen.add(parent)
                parent = indexed[parent].get('parent')
        for key in ('project', 'memory', 'shared'):
            if key not in indexed or not indexed[key]['folder']:
                raise ValueError('画布缺少必要的项目、记忆或共享池容器')
        if indexed['project'].get('parent') is not None or indexed['shared'].get('parent') is not None:
            raise ValueError('项目与共享池必须保持独立顶层容器')
        indexed['shared']['isolated'] = True
        for edge in edges:
            if not isinstance(edge, dict) or edge.get('source') not in indexed or edge.get('target') not in indexed:
                raise ValueError('连线端点无效')
            for key, default in [('source_port', 1), ('target_port', 3)]:
                if type(edge.get(key, default)) is not int or edge.get(key, default) not in range(4):
                    raise ValueError('连线锚点无效')
            if not all(isinstance(edge.get(k, ''), str) for k in ('label', 'style', 'color')):
                raise ValueError('连线说明无效')

    def _refresh_canvas(self, entries):
        project = str(Path(self.project_getter()).resolve())
        switched = project != self._canvas_project
        if switched:
            self._canvas_project = project
            self._detail_id = None
            self._hide_details()
            self._layout_read_error = False
            document = self._default_layout(project)
            path = Path(project) / '.workbench-memory' / 'canvas_layout.json'
            try:
                if path.exists():
                    document = json.loads(path.read_text(encoding='utf-8'))
                    self._validate_layout(document)
            except Exception as exc:
                document = self._default_layout(project)
                self._layout_read_error = True
                self.canvas_status.setText(f'布局读取失败，已显示临时画布，原文件不会覆盖：{exc}')
            self.canvas.load(document, reset_history=True)
        document = self.canvas.snapshot()
        indexed = {n['id']: n for n in document['nodes']}
        next_slot = sum(1 for n in document['nodes'] if n.get('entry_id'))
        added = []
        for entry in entries:
            key = 'memory:' + str(entry['id'])
            if key not in indexed:
                index = next_slot
                next_slot += 1
                added.append(key)
                document['nodes'].append(dict(id=key, name=entry.get('title') or entry.get('text', '')[:40] or '记忆',
                    parent='memory' if 'memory' in indexed else None,
                    x=20+(index % 2)*240, y=220+(index//2)*140, w=220, h=120,
                    folder=False, entry_id=str(entry['id']), kind=entry['kind'],
                    path='.workbench-memory/events/', purpose=entry.get('text', '')[:150],
                    role='主脑', access='需单次授权' if entry['kind'] in ('agreement', 'decision', 'preference') else '可读写'))
        self.canvas.load(document)
        # Grow enclosing frames for newly discovered entries without moving saved cards.
        for key in added:
            child = self.canvas.nodes[key]
            parent = child.parentItem()
            while parent:
                parent.data['w'] = max(parent.data['w'], child.pos().x()+child.data['w']+24)
                parent.data['h'] = max(parent.data['h'], child.pos().y()+child.data['h']+24)
                parent.sync_rect()
                child, parent = parent, parent.parentItem()
        self.canvas.before = self.canvas.snapshot()
        self._filter_canvas()
        if switched:
            self.canvas.fit()

    def _filter_canvas(self):
        self.canvas.apply_visibility()
        for node in self.canvas.nodes.values():
            if node.data.get('entry_id') and node.data['entry_id'] not in self._entries:
                node.hide()
        self.canvas.update_edges()

    def _save_canvas(self):
        if not self._same_project() or self._layout_read_error:
            return
        try:
            path = Path(self._canvas_project) / '.workbench-memory' / 'canvas_layout.json'
            for part in (path, *path.parents):
                if part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction()):
                    raise ValueError('拒绝通过链接写入画布配置')
            path.parent.mkdir(parents=True, exist_ok=True)
            document = self.canvas.snapshot()
            self._validate_layout(document)
            temporary = path.with_name('canvas_layout.' + uuid.uuid4().hex + '.tmp')
            try:
                temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
                temporary.replace(path)
            finally:
                if temporary.exists():
                    temporary.unlink()
            self.canvas_status.setText('布局已保存 · 记忆事件流未改写')
            self._filter_canvas()
            if self._detail_id:
                node = self.canvas.nodes.get(self._detail_id)
                if not node:
                    self._detail_id = None
                    self._hide_details()
        except Exception as exc:
            self.canvas_status.setText(f'布局保存失败：{exc}')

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
        self._refresh_context_status()
        self._query_generation += 1
        generation = self._query_generation
        if self._query_job and self._query_job.isRunning():
            self.mem_list.setToolTip("正在读取当前项目记忆…")
            return
        self.mem_list.clear()
        try:
            job = MemoryQueryJob(self.project_getter(), self.current_stage, self.search_edit.text().strip(), self)
            self._query_job = job
            job.loaded.connect(lambda entries, error, token=generation, worker=job:
                               self._query_finished(worker, token, entries, error))
            job.finished.connect(job.deleteLater)
            job.start()
        except Exception as exc:
            self.mem_list.addItem(f"读取失败：{exc}")

    def _query_finished(self, job, generation, entries, error):
        # loaded is emitted just before run returns; do not destroy a live thread.
        job.wait()
        if self._query_job is not job:
            return
        self._query_job = None
        if generation != self._query_generation or Path(job.project).resolve() != Path(self.project_getter()).resolve():
            self.refresh_all()
            return
        self.mem_list.clear()
        if error:
            self.mem_list.addItem(f"读取失败：{error}")
            self.canvas_status.setText(f"读取失败：{error}")
            return
        self._entries = {str(e['id']): e for e in entries}
        self._refresh_canvas(entries)
        for e in entries:
                pin = "📌 " if e.get("pinned") else ""
                kind_cn = {"fact": "事实", "lesson": "经验", "agreement": "约定", "decision": "决策", "risk": "风险"}.get(e["kind"], e["kind"])
                li = QListWidgetItem(f"{pin}[{kind_cn}]  {e.get('text', '')}")
                li.setData(Qt.ItemDataRole.UserRole, e)
                self.mem_list.addItem(li)
        if self.mem_list.count() == 0:
            self.mem_list.addItem("这里很干净，暂时没有这一类的记忆条目。")

    def _add_entry(self) -> None:
        txt = self.new_edit.text().strip()
        if not txt:
            return
        try:
            mf = MemoryFlow(self.project_getter())
            kind = self._selected_kind()
            ev = mf.append_event("user", "propose", kind, {"text": txt})
            if kind in ("fact", "lesson"):
                mf.append_event("user", "confirm", kind, {}, entry_id=ev["entry_id"])
            self.new_edit.clear()
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "记录失败", str(exc))

    def _act(self, action: str) -> None:
        if not self._same_project():
            self.refresh_all()
            return
        cur = self.mem_list.currentItem()
        if not cur:
            return
        e = cur.data(Qt.ItemDataRole.UserRole)
        if not isinstance(e, dict):
            return
        try:
            mf = MemoryFlow(self.project_getter())
            grant_tok = None
            if e["kind"] in ("agreement", "decision", "preference") and action in ("confirm", "restore", "pin"):
                ans = QMessageBox.question(
                    self,
                    "单次授权确认",
                    f"「{e.get('text', '')[:40]}」属于约定/决策/偏好类。\n是否授予本次单次修改权限（60 秒内有效，用完即失效）？",
                )
                if ans != QMessageBox.StandardButton.Yes:
                    return
                grant_tok = mf.issue_grant(e["id"], ttl_seconds=60)["token"]
                if action != "confirm" or e["kind"] == "preference":
                    mf.consume_grant(grant_tok, e["id"])
                    grant_tok = None
            mf.append_event("user", action, e["kind"], {}, entry_id=e["id"], grant_token=grant_tok)
            self.refresh_all()
        except Exception as exc:
            QMessageBox.warning(self, "操作提示", str(exc))

    def _pool_initial_dir(self) -> Path:
        """Remembered real pool directory, otherwise a safe in-project fallback.

        The fallback is a dedicated isolated directory; the old
        ``.workbench-pool-demo`` fixture is never generated or required.
        """
        settings = QSettings("PersonalWorkbench", "DesktopV5")
        saved = str(settings.value(POOL_DIR_SETTINGS_KEY, "") or "").strip()
        if saved:
            candidate = Path(saved).expanduser()
            if candidate.is_dir():
                return candidate
        return Path(self.project_getter()) / ".workbench-shared-pool"

    @staticmethod
    def _remember_pool_dir(root: Path) -> None:
        QSettings("PersonalWorkbench", "DesktopV5").setValue(
            POOL_DIR_SETTINGS_KEY, str(root))

    def _open_pool_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setObjectName("shared_pool_dialog")
        dlg.setWindowTitle("从共享池选择导入（默认隔离，导入为复制）")
        dlg.resize(620, 520)
        d_lay = QVBoxLayout(dlg)
        d_lay.setContentsMargins(16, 16, 16, 16)
        d_lay.setSpacing(10)

        hint = QLabel(
            "选择一个真实共享池目录（或直接编辑路径）。导入只会复制所选条目到当前项目记忆，"
            "不会移动或改写共享池原文；默认回退目录与项目隔离。"
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        d_lay.addWidget(hint)

        path_row = QHBoxLayout()
        path_edit = QLineEdit(str(self._pool_initial_dir()))
        path_edit.setObjectName("pool_path_edit")
        path_edit.setClearButtonEnabled(True)
        browse_btn = QPushButton("选择目录…")
        browse_btn.setObjectName("pool_browse_btn")
        reload_btn = QPushButton("读取目录")
        reload_btn.setObjectName("pool_reload_btn")
        path_row.addWidget(path_edit, 1)
        path_row.addWidget(browse_btn)
        path_row.addWidget(reload_btn)
        d_lay.addLayout(path_row)

        status = QLabel("")
        status.setObjectName("pool_status")
        status.setWordWrap(True)
        d_lay.addWidget(status)

        tree_w = QTreeWidget()
        tree_w.setObjectName("pool_tree")
        tree_w.setHeaderLabels(["共享池文件夹与条目"])
        d_lay.addWidget(tree_w, 1)

        def _current_root() -> Path | None:
            raw = path_edit.text().strip()
            if not raw:
                status.setText("请先选择或输入共享池目录。")
                return None
            return Path(raw).expanduser()

        def _count(node: dict) -> int:
            total = 0
            for child in node.get("children", []):
                total += _count(child) if "children" in child else 1
            return total

        def _add(parent_item, node):
            label = node["name"]
            if "children" not in node and node.get("title"):
                label = f"{node['name']} · {node['title']}"
            it = QTreeWidgetItem([label])
            it.setData(0, Qt.ItemDataRole.UserRole, node)
            if "children" not in node:
                it.setCheckState(0, Qt.CheckState.Unchecked)
                if node.get("error"):
                    it.setToolTip(0, node["error"])
            if parent_item is None:
                tree_w.addTopLevelItem(it)
            else:
                parent_item.addChild(it)
            for child in node.get("children", []):
                _add(it, child)
            it.setExpanded(True)

        def _render(root: Path) -> bool:
            tree_w.clear()
            if not root.is_dir():
                status.setText(
                    f"目录不存在：{root} · 请选择真实共享池目录，或先创建该目录。")
                return False
            try:
                tree = pool_import.scan_pool_tree(root)
            except Exception as exc:
                status.setText(f"读取共享池失败：{exc}")
                return False
            _add(None, tree)
            self._remember_pool_dir(root)
            status.setText(f"当前共享池：{root} · 共 {_count(tree)} 个条目")
            return True

        def _browse():
            start = path_edit.text().strip() or str(Path(self.project_getter()))
            chosen = QFileDialog.getExistingDirectory(dlg, "选择真实共享池目录", start)
            if chosen:
                path_edit.setText(chosen)
                _render(Path(chosen))

        def _reload():
            root = _current_root()
            if root is not None:
                _render(root)

        browse_btn.clicked.connect(_browse)
        reload_btn.clicked.connect(_reload)
        path_edit.returnPressed.connect(_reload)

        btns = QHBoxLayout()
        cancel_b = QPushButton("取消")
        cancel_b.clicked.connect(dlg.reject)
        ok_b = QPushButton("复制导入所选")
        ok_b.setObjectName("pool_import_btn")

        def _do_import():
            root = _current_root()
            if root is None:
                return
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
                status.setText("请先勾选至少一个共享池条目。")
                return
            try:
                mf = MemoryFlow(self.project_getter())
                res = pool_import.import_to_project(root, paths, mf, actor="user")
            except Exception as exc:
                status.setText(f"导入失败：{exc}")
                QMessageBox.warning(dlg, "导入失败", str(exc))
                return
            self._remember_pool_dir(root)
            QMessageBox.information(dlg, "已导入", f"已复制导入 {res['count']} 条到当前项目。")
            dlg.accept()
            self.refresh_all()

        ok_b.clicked.connect(_do_import)
        btns.addStretch()
        btns.addWidget(cancel_b)
        btns.addWidget(ok_b)
        d_lay.addLayout(btns)
        _render(self._pool_initial_dir())
        dlg.exec()

    def closeEvent(self, event):
        if self._query_job is not None:
            self._query_job.wait()
        super().closeEvent(event)


class CanvasNode(QGraphicsRectItem):
    """A real parent item, so a folder carries its entire subtree."""

    def __init__(self, canvas, data):
        super().__init__()
        self.canvas, self.data = canvas, data
        self.resizing = False
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
                      QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsScenePositionChanges)
        self.sync_rect()

    def sync_rect(self):
        self.setRect(0, 0, self.data['w'], 42 if self.data.get('collapsed') else self.data['h'])
        self.update()

    def anchors(self):
        r = self.rect()
        return [QPointF(r.center().x(), 0), QPointF(r.width(), r.center().y()),
                QPointF(r.center().x(), r.height()), QPointF(0, r.center().y())]

    def paint(self, painter, option, widget=None):
        dark = _is_dark()
        is_folder = bool(self.data.get('folder'))
        is_isolated = bool(self.data.get('isolated'))
        is_root = self.parentItem() is None and is_folder and not is_isolated
        if dark:
            if is_isolated:
                pen_col = '#7aa2f7' if self.isSelected() else '#b48a3e'
                brush_col = '#25211a'
                accent_col = '#f5c451'
            elif is_root:
                pen_col = '#7aa2f7' if self.isSelected() else '#48639c'
                brush_col = '#19202e'
                accent_col = '#7aa2f7'
            elif is_folder:
                pen_col = '#7aa2f7' if self.isSelected() else '#356952'
                brush_col = '#17231e'
                accent_col = '#6ee7a8'
            else:
                pen_col = '#7aa2f7' if self.isSelected() else '#434959'
                brush_col = '#252a36'
                accent_col = '#7aa2f7'
            title_col, sub_col = '#e6e9f0', '#9da5b4'
            anchor_pen, anchor_brush = '#7aa2f7', '#1e2128'
        else:
            if is_isolated:
                pen_col = '#2b5fd9' if self.isSelected() else '#d97706'
                brush_col = '#fef9ef'
                accent_col = '#d97706'
            elif is_root:
                pen_col = '#2b5fd9' if self.isSelected() else '#8aa8ec'
                brush_col = '#f3f7ff'
                accent_col = '#2b5fd9'
            elif is_folder:
                pen_col = '#2b5fd9' if self.isSelected() else '#6fc29a'
                brush_col = '#f2faf5'
                accent_col = '#157347'
            else:
                pen_col = '#2b5fd9' if self.isSelected() else '#c5ccd8'
                brush_col = '#ffffff'
                accent_col = '#2b5fd9'
            title_col, sub_col = '#1d2129', '#5e6778'
            anchor_pen, anchor_brush = '#2b5fd9', '#ffffff'

        pen = QPen(QColor(pen_col), 2 if self.isSelected() else 1.2)
        if is_isolated:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(brush_col))
        painter.drawRoundedRect(self.rect(), 9, 9)

        # Left accent bar for file/memory cards
        if not is_folder:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(accent_col))
            painter.drawRoundedRect(QRectF(4, 8, 3, max(18, self.rect().height() - 16)), 1.5, 1.5)

        painter.setPen(QColor(title_col))
        prefix = ('▸ ' if self.data.get('collapsed') else '▾ ') if is_folder else ''
        tx_left = 12 if is_folder else 14
        title = painter.fontMetrics().elidedText(prefix + self.data['name'], Qt.TextElideMode.ElideRight, int(self.rect().width() - tx_left - 10))
        painter.drawText(QRectF(tx_left, 8, self.rect().width() - tx_left - 10, 22), title)
        if not self.data.get('collapsed'):
            painter.setPen(QColor(sub_col))
            text = self.data.get('purpose') or self.data.get('path', '')
            painter.drawText(QRectF(tx_left, 34, self.rect().width() - tx_left - 10, max(18, min(48, self.rect().height() - 42))),
                             Qt.TextFlag.TextWordWrap, text[:120])
            if is_folder:
                painter.drawLine(self.rect().bottomRight()-QPointF(13, 3), self.rect().bottomRight()-QPointF(3, 13))
        painter.setPen(QPen(QColor(anchor_pen), 1))
        painter.setBrush(QColor(anchor_brush))
        for point in self.anchors():
            painter.drawEllipse(point, 3.5, 3.5)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self.canvas.before = self.canvas.snapshot()
        self.canvas.node_selected.emit(self.data['id'])
        anchor = next((i for i, p in enumerate(self.anchors()) if (p-event.pos()).manhattanLength() < 14), None)
        if anchor is not None or self.canvas.mode == 'connect':
            self.canvas.begin_edge(self, anchor if anchor is not None else 1, event.scenePos())
            event.accept()
            return
        if self.data['folder'] and event.pos().x() < 30 and event.pos().y() < 34:
            self.data['collapsed'] = not self.data.get('collapsed', False)
            self.sync_rect()
            self.canvas.apply_visibility()
            self.canvas.commit()
            event.accept()
            return
        self.resizing = not self.data.get('collapsed') and (self.rect().bottomRight()-event.pos()).manhattanLength() < 24
        if self.resizing:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.canvas.draft:
            self.canvas.move_edge(event.scenePos())
        elif self.resizing:
            self.data['w'], self.data['h'] = max(180, event.pos().x()), max(100, event.pos().y())
            self.sync_rect()
            self.canvas.update_edges()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.canvas.draft:
            self.canvas.end_edge(event.scenePos())
        else:
            super().mouseReleaseEvent(event)
            if not self.resizing:
                self.canvas.drop_node(self, event.scenePos())
            self.resizing = False
            self.canvas.commit()

    def itemChange(self, change, value):
        if change in (QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged,
                      QGraphicsItem.GraphicsItemChange.ItemScenePositionHasChanged):
            self.canvas.update_edges()
        return super().itemChange(change, value)


class CanvasEdge(QGraphicsPathItem):
    def __init__(self, canvas, data):
        super().__init__()
        self.canvas, self.data = canvas, data
        self.setZValue(1000)
        self.label = QGraphicsSimpleTextItem(self)
        self.label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.update_path()

    def update_path(self):
        a, b = self.canvas.nodes.get(self.data['source']), self.canvas.nodes.get(self.data['target'])
        if not a or not b:
            self.hide()
            return
        self.setVisible(a.isVisible() and b.isVisible())
        start = a.mapToScene(a.anchors()[self.data.get('source_port', 1)])
        end = b.mapToScene(b.anchors()[self.data.get('target_port', 3)])
        self.setPath(self.canvas.curve(start, end, self.data.get('source_port', 1), self.data.get('target_port', 3)))
        pen = QPen(QColor(self.data.get('color', '#818cf8')), 2)
        pen.setStyle({'实线': Qt.PenStyle.SolidLine, '虚线': Qt.PenStyle.DashLine,
                      '点线': Qt.PenStyle.DotLine}.get(self.data.get('style'), Qt.PenStyle.SolidLine))
        self.setPen(pen)
        self.label.setText(self.data.get('label', ''))
        self.label.setBrush(QColor('#cbd5e1' if _is_dark() else '#475467'))
        self.label.setPos(self.path().pointAtPercent(.5))

    def mousePressEvent(self, event):
        self.canvas.edit_edge(self.data)
        event.accept()


class MemoryCanvas(QGraphicsView):
    node_selected = Signal(str)
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QColor('#161920' if _is_dark() else '#e9eef5'))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.nodes, self.edges = {}, []
        self.document = {'version': 1, 'nodes': [], 'edges': []}
        self.undo_states, self.redo_states = [], []
        self.before = None
        self.mode, self.draft, self.pan_pos = 'select', None, None
        self.setMinimumSize(300, 240)

    def refresh_theme(self):
        self.setBackgroundBrush(QColor('#161920' if _is_dark() else '#e9eef5'))
        self.update_edges()
        self.viewport().update()

    def snapshot(self):
        for node in self.nodes.values():
            node.data.update(x=node.pos().x(), y=node.pos().y(),
                             parent=node.parentItem().data['id'] if node.parentItem() else None)
        return copy.deepcopy(self.document)

    def load(self, document, reset_history=False):
        self.nodes, self.edges, self.draft = {}, [], None
        self.scene().clear()
        self.document = copy.deepcopy(document)
        for data in self.document['nodes']:
            node = CanvasNode(self, data)
            self.nodes[data['id']] = node
            self.scene().addItem(node)
        for node in self.nodes.values():
            parent = self.nodes.get(node.data.get('parent'))
            if parent and parent.data['folder'] and not self.is_descendant(parent, node):
                node.setParentItem(parent)
            node.setPos(node.data.get('x', 0), node.data.get('y', 0))
        for data in self.document['edges']:
            edge = CanvasEdge(self, data)
            self.scene().addItem(edge)
            self.edges.append(edge)
        self.apply_visibility()
        if reset_history:
            self.undo_states, self.redo_states = [], []
        self.before = self.snapshot()

    @staticmethod
    def is_descendant(node, ancestor):
        while node:
            if node is ancestor:
                return True
            node = node.parentItem()
        return False

    def apply_visibility(self):
        for node in self.nodes.values():
            parent, visible = node.parentItem(), True
            while parent:
                visible = visible and not parent.data.get('collapsed', False)
                parent = parent.parentItem()
            node.setVisible(visible)
        self.update_edges()

    def update_edges(self):
        for edge in self.edges:
            edge.update_path()

    def commit(self):
        current = self.snapshot()
        if self.before is not None and current != self.before:
            self.undo_states.append(self.before)
            self.undo_states = self.undo_states[-80:]
            self.redo_states.clear()
            self.before = current
            self.changed.emit()
        self.scene().setSceneRect(self.scene().itemsBoundingRect().adjusted(-120, -120, 120, 120))

    def history(self, redo=False):
        source = self.redo_states if redo else self.undo_states
        target = self.undo_states if redo else self.redo_states
        if source:
            target.append(self.snapshot())
            self.load(source.pop())
            self.changed.emit()

    def set_mode(self, mode):
        self.mode = mode
        self.setCursor(Qt.CursorShape.OpenHandCursor if mode == 'hand' else Qt.CursorShape.ArrowCursor)

    def zoom(self, factor):
        scale = max(.15, min(3., self.transform().m11()*factor))
        self.resetTransform()
        self.scale(scale, scale)
        if hasattr(self, 'zoom_label'):
            self.zoom_label.setText(f'{round(scale*100)}%')

    def fit(self):
        self.fitInView(self.scene().itemsBoundingRect().adjusted(-25, -25, 25, 25), Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom(1)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.15 if event.angleDelta().y() > 0 else 1/1.15)
            event.accept()
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton or (self.mode == 'hand' and event.button() == Qt.MouseButton.LeftButton):
            self.pan_pos = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.pan_pos is not None:
            delta = event.position().toPoint() - self.pan_pos
            self.pan_pos = event.position().toPoint()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()-delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()-delta.y())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.pan_pos is not None:
            self.pan_pos = None
            self.set_mode(self.mode)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() in (Qt.Key.Key_Z, Qt.Key.Key_Y):
            self.history(event.key() == Qt.Key.Key_Y)
        elif event.key() in (Qt.Key.Key_V, Qt.Key.Key_H, Qt.Key.Key_L):
            self.set_mode({Qt.Key.Key_V: 'select', Qt.Key.Key_H: 'hand', Qt.Key.Key_L: 'connect'}[event.key()])
        else:
            super().keyPressEvent(event)

    @staticmethod
    def curve(start, end, source_port=1, target_port=3):
        directions = [QPointF(0, -1), QPointF(1, 0), QPointF(0, 1), QPointF(-1, 0)]
        distance = max(60, (end-start).manhattanLength()*.35)
        path = QPainterPath(start)
        path.cubicTo(start + directions[source_port]*distance, end + directions[target_port]*distance, end)
        return path

    def begin_edge(self, node, port, pos):
        preview = QGraphicsPathItem()
        preview.setPen(QPen(QColor('#6366f1'), 2, Qt.PenStyle.DashLine))
        preview.setZValue(2000)
        self.scene().addItem(preview)
        self.draft = (node, port, preview)
        self.move_edge(pos)

    def move_edge(self, pos):
        node, port, preview = self.draft
        preview.setPath(self.curve(node.mapToScene(node.anchors()[port]), pos, port))

    def end_edge(self, pos):
        source, port, preview = self.draft
        self.scene().removeItem(preview)
        self.draft = None
        for target in self.scene().items(pos):
            if isinstance(target, CanvasNode) and target is not source:
                local = target.mapFromScene(pos)
                target_port = min(range(4), key=lambda i: (target.anchors()[i]-local).manhattanLength())
                data = dict(id=uuid.uuid4().hex, source=source.data['id'], target=target.data['id'],
                            source_port=port, target_port=target_port, label='', style='实线', color='#818cf8')
                self.document['edges'].append(data)
                edge = CanvasEdge(self, data)
                self.scene().addItem(edge)
                self.edges.append(edge)
                self.commit()
                break

    def drop_node(self, node, pos):
        if node.data['id'] in ('project', 'shared'):
            return
        parent = None
        for item in self.scene().items(pos):
            if isinstance(item, CanvasNode) and item.data['folder'] and not item.data.get('collapsed') and not self.is_descendant(item, node):
                if item.data.get('isolated'):
                    continue
                parent = item
                break
        scene_pos = node.scenePos()
        node.setParentItem(parent)
        node.setPos(parent.mapFromScene(scene_pos) if parent else scene_pos)
        self.apply_visibility()

    def add_node(self, folder=False):
        presets = (
            ['.workbench-memory/', '.workbench/', 'projects/', 'shared/inbox/', '自定义目录/']
            if folder
            else ['decisions.jsonl', 'facts.jsonl', 'rules.md', 'links.json', 'custom_notes.jsonl']
        )
        name, ok = QInputDialog.getItem(
            self,
            '新增文件夹框' if folder else '新增文件/记忆卡',
            '选择常用模板（也可直接微调名称）：',
            presets,
            0,
            True,
        )
        if not ok or not name.strip():
            return
        self.before = self.snapshot()
        selected = next((n for n in self.nodes.values() if n.isSelected() and n.data['folder'] and not n.data.get('isolated')), self.nodes.get('project'))
        data = dict(id=uuid.uuid4().hex, name=name.strip(), folder=folder,
                    parent=selected.data['id'] if selected else None, x=40, y=100,
                    w=340 if folder else 230, h=240 if folder else 120, path='', purpose='', role='主脑', access='可读写')
        self.document['nodes'].append(data)
        node = CanvasNode(self, data)
        self.nodes[data['id']] = node
        self.scene().addItem(node)
        node.setParentItem(selected)
        node.setPos(40, 100)
        if selected:
            selected.data['collapsed'] = False
            selected.sync_rect()
        self.apply_visibility()
        self.commit()
        self.node_selected.emit(data['id'])

    def auto_wrap(self):
        self.before = self.snapshot()
        def wrap(node):
            children = [c for c in node.childItems() if isinstance(c, CanvasNode)]
            for child in children:
                wrap(child)
            if children:
                bounds = QRectF()
                for child in children:
                    bounds = bounds.united(child.mapRectToParent(child.rect()))
                shift = QPointF(max(0, 24-bounds.left()), max(0, 90-bounds.top()))
                for child in children:
                    child.setPos(child.pos()+shift)
                node.data['w'] = max(260, bounds.right()+shift.x()+24)
                node.data['h'] = max(160, bounds.bottom()+shift.y()+24)
                node.sync_rect()
        for node in self.nodes.values():
            if not node.parentItem():
                wrap(node)
        self.update_edges()
        self.commit()
        self.fit()

    def edit_edge(self, data):
        dlg = QDialog(self)
        dlg.setWindowTitle('编辑自定义连线')
        form = QFormLayout(dlg)
        label = QLineEdit(data.get('label', ''))
        style = QComboBox()
        style.addItems(['实线', '虚线', '点线'])
        style.setCurrentText(data.get('style', '实线'))
        color = QPushButton(data.get('color', '#818cf8'))
        def choose_color():
            chosen = QColorDialog.getColor(QColor(color.text()), dlg)
            if chosen.isValid():
                color.setText(chosen.name())
        color.clicked.connect(choose_color)
        form.addRow('标签', label)
        form.addRow('线型', style)
        form.addRow('颜色', color)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        delete = buttons.addButton('删除连线', QDialogButtonBox.ButtonRole.DestructiveRole)
        delete.clicked.connect(lambda: dlg.done(2))
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        result = dlg.exec()
        if result:
            self.before = self.snapshot()
            if result == 2:
                self.document['edges'].remove(data)
            else:
                data.update(label=label.text(), style=style.currentText(), color=color.text())
            previous = self.before
            self.load(self.document)
            self.before = previous
            self.commit()
