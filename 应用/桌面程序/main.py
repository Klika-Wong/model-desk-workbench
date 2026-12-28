"""Personal Workbench — Clean, Codex-inspired Native PySide6 Desktop App (v5)."""
from __future__ import annotations

from pathlib import Path
import os
import sys

APP_DIR = Path(__file__).resolve().parent
WORKBENCH_ROOT = Path(os.environ.get("WORKBENCH_HOME", str(APP_DIR.parent)))
CORE_DIR = APP_DIR.parent / "协作核心"
for p in (str(APP_DIR), str(CORE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from PySide6.QtCore import QEvent, QObject, QSettings, Qt, QThread, QTimer  # noqa: E402
from PySide6.QtGui import QIcon, QKeySequence, QShortcut  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from styles import CLEAN_LIGHT_QSS, get_theme_qss  # noqa: E402
import worktree_runner  # noqa: E402


def _load_native_panels():
    global FilesAndRulesPanel, WorkspaceScanJob, MemoryCleanPanel, MemoryQueryJob
    global SettingsAndMorePanel, StagesPanel, TasksCleanPanel, UsageCalendarPanel, CollaborationPoolPanel
    if "CollaborationPoolPanel" in globals():
        return
    from panels_files import FilesAndRulesPanel, WorkspaceScanJob
    from panels_memory_clean import MemoryCleanPanel, MemoryQueryJob
    from panels_settings import SettingsAndMorePanel
    from panels_stages import StagesPanel
    from panels_tasks_clean import TasksCleanPanel
    from panels_usage import UsageCalendarPanel
    try:
        from panels_pool import CollaborationPoolPanel
    except Exception:
        CollaborationPoolPanel = None


# Keep the original public names for clients that import this module directly.
# launch.py uses runpy.run_path; only the native window needs the legacy panels.
if __name__ not in ("<run_path>", "__main__"):
    _load_native_panels()


class CommandPaletteDialog(QDialog):
    """Quick command palette (Ctrl+K) for jumping to pages, actions, and projects."""

    def __init__(self, actions: list[tuple[str, object]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("命令面板 · Ctrl+K")
        self.setModal(True)
        self.resize(520, 380)
        self._actions = actions

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("输入页面、命令或项目名以跳转…")
        self.filter_input.textChanged.connect(self._refilter)
        self.filter_input.returnPressed.connect(self._run_selected)
        lay.addWidget(self.filter_input)

        self.list_widget = QListWidget()
        self.list_widget.itemActivated.connect(lambda _it: self._run_selected())
        lay.addWidget(self.list_widget, 1)

        hint = QLabel("Enter 执行选中项  |  Esc 关闭")
        hint.setObjectName("Muted")
        lay.addWidget(hint)

        self._refilter("")
        self.filter_input.setFocus()

    def _refilter(self, text: str) -> None:
        q = text.strip().lower()
        self.list_widget.clear()
        for label, cb in self._actions:
            if not q or q in label.lower():
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, cb)
                self.list_widget.addItem(item)
        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def _run_selected(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        cb = item.data(Qt.ItemDataRole.UserRole)
        self.accept()
        if callable(cb):
            cb()


class WorkbenchMainWindow(QMainWindow):
    """Calm, spacious, Codex-inspired native desktop workbench (v5)."""

    def __init__(self, initial_root: Path | None = None):
        _load_native_panels()
        super().__init__()
        self.setObjectName("WorkbenchWindow")
        self._close_retry = QTimer(self)
        self._close_retry.setInterval(150)
        self._close_retry.timeout.connect(self.close)
        self.workbench_root = (initial_root or WORKBENCH_ROOT).resolve()
        self.active_project = str(self.workbench_root)
        self.settings = QSettings("PersonalWorkbench", "DesktopV5")
        self._sidebar_collapsed = bool(self.settings.value("sidebar_collapsed", False, type=bool))
        self._sidebar_width = max(184, min(340, int(self.settings.value("sidebar_width", 228))))
        self._dock_expanded = True
        self._dock_height = max(140, int(self.settings.value("dock_height", 210)))
        self._dock_unread = 0
        self._dock_fullscreen = False
        self._pre_fs_dock_expanded = True
        self._pre_fs_dock_height = self._dock_height
        self._pre_fs_splitter_sizes: list[int] = []
        self._dock_fs_placeholder: QWidget | None = None
        self._initial_dock_applied = False
        self._theme = str(self.settings.value("theme", "light") or "light")
        self.pool_panel = None
        self._settings_dialog: QDialog | None = None

        self.setWindowTitle("个人中台")
        ico = APP_DIR / "app.ico"
        if ico.is_file():
            self.setWindowIcon(QIcon(str(ico)))
        self.resize(1280, 820)
        self._build_ui()
        self._bind_shortcuts()
        self._apply_theme(self._theme, refresh_panels=False)
        self._apply_sidebar_state(save=False)
        self._load_roots()
        self._refresh_current_project()

    def get_active_project(self) -> str:
        return self.active_project

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QHBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.splitterMoved.connect(self._on_sidebar_splitter_moved)

        # Left Graphite Sidebar (resizable 184-340px, collapsible to 60px)
        self.sidebar = QFrame()
        self.sidebar.setObjectName("SideBar")
        self.sidebar.setMinimumWidth(184)
        self.sidebar.setMaximumWidth(340)
        sb = QVBoxLayout(self.sidebar)
        sb.setContentsMargins(10, 14, 10, 12)
        sb.setSpacing(8)

        self.brand_lbl = QLabel("个人中台 · v5")
        self.brand_lbl.setObjectName("BrandTitle")
        sb.addWidget(self.brand_lbl)

        self.cmd_btn = QPushButton("⌘  搜索 / 命令 (Ctrl+K)")
        self.cmd_btn.setObjectName("SideActionBtn")
        self.cmd_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmd_btn.clicked.connect(self._open_command_palette)
        sb.addWidget(self.cmd_btn)

        # Navigation entries
        self.nav_buttons: list[QPushButton] = []
        self._nav_specs: list[tuple[str, str]] = []
        nav_defs: list[tuple[str, str]] = []
        if CollaborationPoolPanel is not None:
            nav_defs.append(("⚡", "协作交互池"))
        nav_defs.extend(
            [
                ("📋", "任务与阶段"),
                ("📅", "用量日历"),
                ("📁", "项目文件"),
                ("🧠", "记忆架构"),
            ]
        )
        self.PAGE_TITLES = tuple(label for _, label in nav_defs)

        for idx, (icon, label) in enumerate(nav_defs):
            btn = QPushButton(f"{icon}  {label}")
            btn.setObjectName("NavBtn")
            btn.setToolTip(label)
            btn.clicked.connect(lambda _c=False, i=idx: self._switch_page(i))
            sb.addWidget(btn)
            self.nav_buttons.append(btn)
            self._nav_specs.append((icon, label))

        # Reserved disabled slot for Pet Space
        self.pet_reserved_btn = QPushButton("🐾  电子宠物空间（预留 · 未启用）")
        self.pet_reserved_btn.setObjectName("NavBtn")
        self.pet_reserved_btn.setEnabled(False)
        self.pet_reserved_btn.setToolTip("🐾 电子宠物空间（预留 · 未启用）")
        sb.addWidget(self.pet_reserved_btn)

        sb.addSpacing(6)
        self.proj_head_widget = QWidget()
        proj_head = QHBoxLayout(self.proj_head_widget)
        proj_head.setContentsMargins(2, 0, 2, 0)
        self.proj_lbl = QLabel("项目文件夹")
        proj_head.addWidget(self.proj_lbl)
        self.add_root_btn = QPushButton("+ 添加")
        self.add_root_btn.setObjectName("SideActionBtn")
        self.add_root_btn.clicked.connect(self._add_root_dialog)
        proj_head.addStretch()
        proj_head.addWidget(self.add_root_btn)
        sb.addWidget(self.proj_head_widget)

        self.roots_list = QListWidget()
        self.roots_list.itemClicked.connect(self._on_root_switched)
        sb.addWidget(self.roots_list, 1)

        self._collapsed_spacer = QWidget()
        self._collapsed_spacer.setSizePolicy(
            self.roots_list.sizePolicy().horizontalPolicy(),
            self.roots_list.sizePolicy().verticalPolicy(),
        )
        self._collapsed_spacer.setVisible(False)
        sb.addWidget(self._collapsed_spacer, 1)

        # Bottom low-frequency entry: Settings modal trigger
        self.settings_nav_btn = QPushButton("⚙  设置与更多")
        self.settings_nav_btn.setObjectName("NavBtn")
        self.settings_nav_btn.setToolTip("设置与更多 (Ctrl+,)")
        self.settings_nav_btn.clicked.connect(self._open_settings_dialog)
        sb.addWidget(self.settings_nav_btn)

        self.main_splitter.addWidget(self.sidebar)

        # Right Workspace Area
        self.right_pane = QWidget()
        self.right_pane.installEventFilter(self)
        r_lay = QVBoxLayout(self.right_pane)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(0)

        topbar = QFrame()
        topbar.setObjectName("TopBar")
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(16, 10, 16, 10)
        tb.setSpacing(10)

        self.side_toggle_btn = QPushButton("☰")
        self.side_toggle_btn.setObjectName("CompactBtn")
        self.side_toggle_btn.setToolTip("收起 / 展开侧边栏 (Ctrl+B)")
        self.side_toggle_btn.setFixedSize(34, 30)
        self.side_toggle_btn.clicked.connect(self._toggle_sidebar)
        tb.addWidget(self.side_toggle_btn)

        self.page_title = QLabel(self.PAGE_TITLES[0])
        self.page_title.setObjectName("PageTitle")
        self.proj_sub = QLabel(self.workbench_root.name)
        self.proj_sub.setObjectName("Muted")
        tb.addWidget(self.page_title)
        tb.addWidget(self.proj_sub)
        tb.addStretch()

        self.brain_pill = QPushButton("主脑切换方案未生成")
        self.brain_pill.setObjectName("StatusPill")
        self.brain_pill.setToolTip("点击打开模型与思考强度设置")
        self.brain_pill.clicked.connect(self._open_settings_dialog)
        tb.addWidget(self.brain_pill)

        self.theme_btn = QPushButton("🌙 深色")
        self.theme_btn.setToolTip("切换浅色 / 深色主题")
        self.theme_btn.clicked.connect(self._toggle_theme)
        tb.addWidget(self.theme_btn)

        self.top_settings_btn = QPushButton("⚙ 设置")
        self.top_settings_btn.setToolTip("打开设置窗口 (Ctrl+,)")
        self.top_settings_btn.clicked.connect(self._open_settings_dialog)
        tb.addWidget(self.top_settings_btn)

        r_lay.addWidget(topbar)

        # Vertical splitter: Main Page Stack (top) + Collapsible Bottom Dock (bottom)
        self.work_splitter = QSplitter(Qt.Orientation.Vertical)
        self.work_splitter.setChildrenCollapsible(False)
        self.work_splitter.splitterMoved.connect(self._on_dock_splitter_moved)

        self.stack = QStackedWidget()
        self.stack.setMinimumHeight(120)
        self.tasks_panel = TasksCleanPanel(self.get_active_project)
        self.stages_panel = StagesPanel(self.get_active_project)
        self.task_tabs = QTabWidget()
        self.task_tabs.addTab(self.tasks_panel, "单次指令")
        self.task_tabs.addTab(self.stages_panel, "协作阶段")
        self.usage_panel = UsageCalendarPanel(self.get_active_project)
        self.files_panel = FilesAndRulesPanel(self.get_active_project)
        self.memory_panel = MemoryCleanPanel(self.get_active_project)

        if CollaborationPoolPanel is not None:
            self.pool_panel = CollaborationPoolPanel(self.get_active_project)
            self.stack.addWidget(self.pool_panel)

        for p in (self.task_tabs, self.usage_panel, self.files_panel, self.memory_panel):
            self.stack.addWidget(p)

        self.work_splitter.addWidget(self.stack)

        # Collapsible Bottom Dock (expanded by default)
        self.bottom_dock = self._build_bottom_dock()
        self.work_splitter.addWidget(self.bottom_dock)
        self.work_splitter.setStretchFactor(0, 1)
        self.work_splitter.setStretchFactor(1, 0)

        r_lay.addWidget(self.work_splitter, 1)
        self.main_splitter.addWidget(self.right_pane)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)

        root_lay.addWidget(self.main_splitter)

        # Settings panel lives inside an independent modal QDialog (still kept as self.settings_panel)
        self.settings_panel = SettingsAndMorePanel(
            self.get_active_project,
            on_brain_changed=self._update_brain,
            on_theme_toggle=self._toggle_theme,
        )

        self._switch_page(0)
        self._apply_dock_state(save=False)

    def _build_bottom_dock(self) -> QFrame:
        dock = QFrame()
        dock.setObjectName("BottomDock")
        d_lay = QVBoxLayout(dock)
        d_lay.setContentsMargins(0, 0, 0, 0)
        d_lay.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("DockBar")
        bar.setFixedHeight(44)
        b_lay = QHBoxLayout(bar)
        b_lay.setContentsMargins(12, 6, 12, 6)
        b_lay.setSpacing(8)

        self.dock_toggle_btn = QPushButton("▲ 终端与对话")
        self.dock_toggle_btn.setObjectName("CompactBtn")
        self.dock_toggle_btn.setFixedHeight(28)
        self.dock_toggle_btn.setToolTip("展开 / 收起底部面板 (Ctrl+`)")
        self.dock_toggle_btn.clicked.connect(self._toggle_dock)
        b_lay.addWidget(self.dock_toggle_btn)

        self.dock_term_btn = QPushButton("终端")
        self.dock_term_btn.setObjectName("CompactBtn")
        self.dock_term_btn.setFixedHeight(28)
        self.dock_term_btn.setCheckable(True)
        self.dock_term_btn.setChecked(True)
        self.dock_term_btn.clicked.connect(lambda: self._switch_dock_mode(0))
        b_lay.addWidget(self.dock_term_btn)

        self.dock_chat_btn = QPushButton("对话摘要")
        self.dock_chat_btn.setObjectName("CompactBtn")
        self.dock_chat_btn.setFixedHeight(28)
        self.dock_chat_btn.setCheckable(True)
        self.dock_chat_btn.setChecked(False)
        self.dock_chat_btn.clicked.connect(lambda: self._switch_dock_mode(1))
        b_lay.addWidget(self.dock_chat_btn)

        self.dock_unread_lbl = QLabel("")
        self.dock_unread_lbl.setObjectName("UnreadBadge")
        self.dock_unread_lbl.setVisible(False)
        b_lay.addWidget(self.dock_unread_lbl)
        b_lay.addStretch(1)

        self.dock_collapse_bar_btn = QPushButton("⌄ 收起终端")
        self.dock_collapse_bar_btn.setObjectName("CompactBtn")
        self.dock_collapse_bar_btn.setFixedHeight(28)
        self.dock_collapse_bar_btn.setMinimumWidth(180)
        self.dock_collapse_bar_btn.setMaximumWidth(360)
        self.dock_collapse_bar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dock_collapse_bar_btn.setToolTip("向下收起终端或退出全屏")
        self.dock_collapse_bar_btn.clicked.connect(self._on_dock_down_bar_clicked)
        b_lay.addWidget(self.dock_collapse_bar_btn, 2)
        b_lay.addStretch(1)

        self.dock_fullscreen_btn = QPushButton("⤢ 全屏")
        self.dock_fullscreen_btn.setObjectName("CompactBtn")
        self.dock_fullscreen_btn.setFixedHeight(28)
        self.dock_fullscreen_btn.setCheckable(True)
        self.dock_fullscreen_btn.setToolTip("一键全屏覆盖工作台内容区")
        self.dock_fullscreen_btn.clicked.connect(self._toggle_dock_fullscreen)
        b_lay.addWidget(self.dock_fullscreen_btn)

        d_lay.addWidget(bar)

        self.dock_body = QWidget()
        body_lay = QVBoxLayout(self.dock_body)
        body_lay.setContentsMargins(10, 8, 10, 8)
        body_lay.setSpacing(6)

        self.dock_stack = QStackedWidget()

        # Mode 0: Terminal
        term_w = QWidget()
        t_lay = QVBoxLayout(term_w)
        t_lay.setContentsMargins(0, 0, 0, 0)
        t_lay.setSpacing(6)
        self.terminal_output = QPlainTextEdit()
        self.terminal_output.setObjectName("TerminalOutput")
        self.terminal_output.setReadOnly(True)
        self.terminal_output.setPlainText(
            f"[workbench] 就绪 · 当前项目: {self.workbench_root.name}\n"
            "[workbench] 输入 help 查看可用内置状态命令；后台日志将静默追加到此处。"
        )
        t_lay.addWidget(self.terminal_output, 1)

        in_row = QHBoxLayout()
        self.terminal_input = QLineEdit()
        self.terminal_input.setPlaceholderText("输入状态命令（如 help / status / project / clear）…")
        self.terminal_input.returnPressed.connect(self._run_terminal_command)
        run_btn = QPushButton("运行")
        run_btn.setObjectName("PrimaryBtn")
        run_btn.clicked.connect(self._run_terminal_command)
        in_row.addWidget(self.terminal_input, 1)
        in_row.addWidget(run_btn)
        t_lay.addLayout(in_row)
        self.dock_stack.addWidget(term_w)

        # Mode 1: Conversation Summary
        chat_w = QWidget()
        c_lay = QVBoxLayout(chat_w)
        c_lay.setContentsMargins(0, 0, 0, 0)
        self.chat_summary_box = QPlainTextEdit()
        self.chat_summary_box.setReadOnly(True)
        self.chat_summary_box.setPlainText(
            "【主脑】已就绪，等待任务派发或阶段验收。\n"
            "【执行端】所有后台输出仅记录在终端缓冲，不打断当前界面。"
        )
        c_lay.addWidget(self.chat_summary_box, 1)
        self.dock_stack.addWidget(chat_w)

        body_lay.addWidget(self.dock_stack, 1)
        d_lay.addWidget(self.dock_body, 1)
        return dock

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self._toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._open_command_palette)
        QShortcut(QKeySequence("Ctrl+`"), self, activated=self._toggle_dock)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=self._open_settings_dialog)

    # ---------- Sidebar Collapse & Splitter Persistence ----------
    def _on_sidebar_splitter_moved(self, _pos: int, _index: int) -> None:
        if self._sidebar_collapsed:
            return
        sizes = self.main_splitter.sizes()
        if sizes and 184 <= sizes[0] <= 340:
            self._sidebar_width = sizes[0]
            self.settings.setValue("sidebar_width", self._sidebar_width)

    def _toggle_sidebar(self) -> None:
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._apply_sidebar_state(save=True)

    def _apply_sidebar_state(self, save: bool = True) -> None:
        collapsed = self._sidebar_collapsed
        if collapsed:
            self.sidebar.setMinimumWidth(60)
            self.sidebar.setMaximumWidth(60)
            self.main_splitter.setSizes([60, max(400, self.width() - 60)])
            self.brand_lbl.setText("中")
            self.cmd_btn.setText("⌘K")
            self.pet_reserved_btn.setText("🐾")
            self.settings_nav_btn.setText("⚙")
            for btn, (icon, _label) in zip(self.nav_buttons, self._nav_specs):
                btn.setText(icon)
        else:
            self.sidebar.setMinimumWidth(184)
            self.sidebar.setMaximumWidth(340)
            self.main_splitter.setSizes([self._sidebar_width, max(400, self.width() - self._sidebar_width)])
            self.brand_lbl.setText("个人中台 · v5")
            self.cmd_btn.setText("⌘  搜索 / 命令 (Ctrl+K)")
            self.pet_reserved_btn.setText("🐾  电子宠物空间（预留 · 未启用）")
            self.settings_nav_btn.setText("⚙  设置与更多")
            for btn, (icon, label) in zip(self.nav_buttons, self._nav_specs):
                btn.setText(f"{icon}  {label}")

        self.proj_head_widget.setVisible(not collapsed)
        self.roots_list.setVisible(not collapsed)
        self._collapsed_spacer.setVisible(collapsed)
        if save:
            self.settings.setValue("sidebar_collapsed", collapsed)

    # ---------- Bottom Dock Collapse, Fullscreen, Unread Badge, & Commands ----------
    def eventFilter(self, watched, event):
        if watched is getattr(self, "right_pane", None) and event.type() == QEvent.Type.Resize:
            if self._dock_fullscreen:
                self.bottom_dock.setGeometry(0, 0, self.right_pane.width(), self.right_pane.height())
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._initial_dock_applied:
            self._initial_dock_applied = True
            if not self._dock_fullscreen:
                self._apply_dock_state(save=False)

    def _on_dock_splitter_moved(self, _pos: int, _index: int) -> None:
        if not self._dock_expanded or self._dock_fullscreen:
            return
        sizes = self.work_splitter.sizes()
        if len(sizes) >= 2 and sizes[1] >= 120:
            total = sum(sizes)
            max_h = max(420, total - 120)
            self._dock_height = max(140, min(max_h, sizes[1]))
            self.settings.setValue("dock_height", self._dock_height)

    def _sync_dock_buttons(self) -> None:
        if self._dock_fullscreen:
            self.dock_toggle_btn.setText("▼ 终端与对话")
            self.dock_collapse_bar_btn.setText("⌄ 退出全屏（恢复原尺寸）")
            self.dock_fullscreen_btn.setChecked(True)
            self.dock_fullscreen_btn.setText("⤡ 退出全屏")
        elif self._dock_expanded:
            self.dock_toggle_btn.setText("▼ 终端与对话")
            self.dock_collapse_bar_btn.setText("⌄ 收起终端")
            self.dock_fullscreen_btn.setChecked(False)
            self.dock_fullscreen_btn.setText("⤢ 全屏")
        else:
            self.dock_toggle_btn.setText("▲ 终端与对话")
            self.dock_collapse_bar_btn.setText("⌃ 展开终端")
            self.dock_fullscreen_btn.setChecked(False)
            self.dock_fullscreen_btn.setText("⤢ 全屏")
        for btn in (self.dock_fullscreen_btn,):
            btn.setProperty("active", "true" if self._dock_fullscreen else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _toggle_dock(self) -> None:
        if self._dock_fullscreen:
            self._exit_dock_fullscreen()
            return
        self._dock_expanded = not self._dock_expanded
        self._apply_dock_state(save=True)

    def _on_dock_down_bar_clicked(self) -> None:
        if self._dock_fullscreen:
            self._exit_dock_fullscreen()
            return
        self._dock_expanded = not self._dock_expanded
        self._apply_dock_state(save=True)

    def _toggle_dock_fullscreen(self) -> None:
        if self._dock_fullscreen:
            self._exit_dock_fullscreen()
        else:
            self._enter_dock_fullscreen()

    def _enter_dock_fullscreen(self) -> None:
        if self._dock_fullscreen:
            return
        sizes = list(self.work_splitter.sizes())
        self._pre_fs_dock_expanded = self._dock_expanded
        self._pre_fs_dock_height = self._dock_height
        self._pre_fs_splitter_sizes = sizes
        placeholder_h = sizes[1] if len(sizes) >= 2 and sizes[1] > 0 else (self._dock_height if self._dock_expanded else 44)
        if self._dock_fs_placeholder is None:
            self._dock_fs_placeholder = QWidget()
        self._dock_fs_placeholder.setFixedHeight(placeholder_h)
        self.bottom_dock.setParent(self.right_pane)
        self.work_splitter.addWidget(self._dock_fs_placeholder)
        if len(sizes) >= 2 and sum(sizes) > 0:
            self.work_splitter.setSizes(sizes)
        self.dock_body.setVisible(True)
        self.bottom_dock.setMinimumHeight(0)
        self.bottom_dock.setMaximumHeight(16777215)
        self.bottom_dock.setGeometry(0, 0, self.right_pane.width(), self.right_pane.height())
        self.bottom_dock.show()
        self.bottom_dock.raise_()
        self._dock_fullscreen = True
        self._dock_unread = 0
        self.dock_unread_lbl.setVisible(False)
        self._sync_dock_buttons()

    def _exit_dock_fullscreen(self) -> None:
        if not self._dock_fullscreen:
            return
        if self._dock_fs_placeholder is not None:
            self._dock_fs_placeholder.setParent(None)
        self.work_splitter.addWidget(self.bottom_dock)
        self.work_splitter.setStretchFactor(0, 1)
        self.work_splitter.setStretchFactor(1, 0)
        self._dock_fullscreen = False
        self._dock_expanded = self._pre_fs_dock_expanded
        self._dock_height = self._pre_fs_dock_height
        self._apply_dock_state(save=False)
        if self._dock_expanded and len(self._pre_fs_splitter_sizes) >= 2 and sum(self._pre_fs_splitter_sizes) > 0:
            self.work_splitter.setSizes(self._pre_fs_splitter_sizes)
        self._sync_dock_buttons()

    def _apply_dock_state(self, save: bool = True) -> None:
        if self._dock_fullscreen:
            self._sync_dock_buttons()
            return
        sizes_sum = sum(self.work_splitter.sizes())
        total = sizes_sum if sizes_sum > 0 else max(400, self.work_splitter.height() or (self.height() - 80))
        if self._dock_expanded:
            max_h = max(420, total - 120)
            target_h = max(140, min(max_h, self._dock_height))
            self.dock_body.setVisible(True)
            self.bottom_dock.setMinimumHeight(140)
            self.bottom_dock.setMaximumHeight(max_h)
            self.work_splitter.setSizes([max(120, total - target_h), target_h])
            self._dock_unread = 0
            self.dock_unread_lbl.setVisible(False)
        else:
            self.dock_body.setVisible(False)
            self.bottom_dock.setMinimumHeight(44)
            self.bottom_dock.setMaximumHeight(44)
            self.work_splitter.setSizes([max(120, total - 44), 44])
        self._sync_dock_buttons()
        if save:
            self.settings.setValue("dock_height", self._dock_height)

    def _switch_dock_mode(self, idx: int) -> None:
        self.dock_stack.setCurrentIndex(idx)
        for i, btn in enumerate((self.dock_term_btn, self.dock_chat_btn)):
            btn.setChecked(i == idx)
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if not self._dock_expanded:
            self._dock_expanded = True
            self._apply_dock_state(save=False)

    def append_dock_log(self, text: str) -> None:
        """Append log line silently; increment unread badge when collapsed without auto-expanding."""
        self.terminal_output.appendPlainText(text)
        if not self._dock_expanded:
            self._dock_unread += 1
            self.dock_unread_lbl.setText(f"{self._dock_unread} 条未读")
            self.dock_unread_lbl.setVisible(True)

    def _run_terminal_command(self) -> None:
        cmd = self.terminal_input.text().strip()
        if not cmd:
            return
        self.terminal_input.clear()
        self.terminal_output.appendPlainText(f"> {cmd}")
        low = cmd.lower()
        if low == "clear":
            self.terminal_output.clear()
        elif low == "help":
            self.terminal_output.appendPlainText("可用命令: help | status | project | clear")
        elif low == "project":
            self.terminal_output.appendPlainText(f"当前激活项目: {self.active_project}")
        elif low == "status":
            self.terminal_output.appendPlainText(
                f"主题: {self._theme} | 阶段任务运行中: {self.stages_panel.job is not None} | 方案: {self.brain_pill.text()}"
            )
        else:
            self.terminal_output.appendPlainText(f"[demo-echo] 已记录命令: {cmd}")

    # ---------- Theme Toggle ----------
    def _sync_windows_titlebar(self, dark: bool) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            val = ctypes.c_int(1 if dark else 0)
            dwm = ctypes.windll.dwmapi
            # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 2004+ / Win11), 19 for older Win10
            for attr in (20, 19):
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def _toggle_theme(self) -> None:
        next_theme = "dark" if self._theme != "dark" else "light"
        self._apply_theme(next_theme, refresh_panels=True)

    def _apply_theme(self, theme_name: str, refresh_panels: bool = True) -> None:
        self._theme = "dark" if str(theme_name).lower() == "dark" else "light"
        self.settings.setValue("theme", self._theme)
        app = QApplication.instance()
        if app is not None:
            app.setProperty("wb_theme", self._theme)
            app.setStyleSheet(get_theme_qss(self._theme))
        self.theme_btn.setText("☀ 浅色" if self._theme == "dark" else "🌙 深色")
        self._sync_windows_titlebar(self._theme == "dark")

        # Update DiffHighlighter if files_panel exposes one
        hl = getattr(self.files_panel, "diff_highlighter", None)
        if hl is not None and hasattr(hl, "set_dark"):
            hl.set_dark(self._theme == "dark")

        if refresh_panels:
            if self.pool_panel is not None and hasattr(self.pool_panel, "refresh_theme"):
                self.pool_panel.refresh_theme()
            if hasattr(self.memory_panel, "canvas") and hasattr(self.memory_panel.canvas, "refresh_theme"):
                self.memory_panel.canvas.refresh_theme()
            if hasattr(self.usage_panel, "_render_selection"):
                self.usage_panel._render_selection()
            for p in (self.pool_panel, self.tasks_panel, self.stages_panel, self.usage_panel, self.files_panel, self.memory_panel):
                if p is not None:
                    p.update()

    # ---------- Command Palette & Settings Modal ----------
    def _open_command_palette(self) -> None:
        actions: list[tuple[str, object]] = []
        for idx, title in enumerate(self.PAGE_TITLES):
            actions.append((f"跳转页面：{title}", lambda i=idx: self._switch_page(i)))
        actions.extend(
            [
                ("⚙ 打开设置与更多 (Ctrl+,)", self._open_settings_dialog),
                ("🌓 切换浅色 / 深色主题", self._toggle_theme),
                ("⌨ 展开 / 收起底部终端面板 (Ctrl+`)", self._toggle_dock),
                ("◧ 收起 / 展开侧边栏 (Ctrl+B)", self._toggle_sidebar),
            ]
        )
        try:
            for r in worktree_runner.load_workspace_roots(self.workbench_root):
                path = r["path"]
                actions.append((f"📁 切换项目：{r['name']}", lambda p=path: self._activate_project(p)))
        except Exception:
            pass
        dlg = CommandPaletteDialog(actions, self)
        dlg.exec()

    def _open_settings_dialog(self) -> None:
        if self._settings_dialog is None:
            dlg = QDialog(self)
            dlg.setObjectName("SettingsDialog")
            dlg.setWindowTitle("设置与更多")
            dlg.setModal(True)
            dlg.resize(960, 660)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(self.settings_panel)
            self._settings_dialog = dlg
        self.settings_panel.refresh_all()
        if sys.platform == "win32":
            try:
                import ctypes
                val = ctypes.c_int(1 if self._theme == "dark" else 0)
                hwnd = int(self._settings_dialog.winId())
                for attr in (20, 19):
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
            except Exception:
                pass
        self._settings_dialog.exec()

    # ---------- Core Page & Project Switching ----------
    def _update_brain(self, text: str) -> None:
        self.brain_pill.setText(f"主脑切换方案 · {text}")

    def _switch_page(self, idx: int) -> None:
        if idx < 0 or idx >= self.stack.count():
            return
        self.stack.setCurrentIndex(idx)
        self.page_title.setText(self.PAGE_TITLES[idx])
        for i, btn in enumerate(self.nav_buttons):
            btn.setProperty("active", "true" if i == idx else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _load_roots(self) -> None:
        self.roots_list.clear()
        for r in worktree_runner.load_workspace_roots(self.workbench_root):
            it = QListWidgetItem(f"📁  {r['name']}")
            it.setToolTip(r["path"])
            it.setData(Qt.ItemDataRole.UserRole, r["path"])
            self.roots_list.addItem(it)
            if Path(r["path"]).resolve() == Path(self.active_project).resolve():
                self.roots_list.setCurrentItem(it)

    def _add_root_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择项目文件夹")
        if not folder:
            return
        try:
            worktree_runner.add_workspace_root(self.workbench_root, folder)
            self.active_project = str(Path(folder).resolve())
            self._load_roots()
            self._refresh_current_project()
        except Exception as exc:
            QMessageBox.warning(self, "添加失败", str(exc))

    def _on_root_switched(self, item: QListWidgetItem) -> None:
        p = item.data(Qt.ItemDataRole.UserRole)
        if p:
            self._activate_project(p)

    def _activate_project(self, path: str) -> None:
        self.active_project = path
        self._load_roots()
        self._refresh_current_project()
        self.append_dock_log(f"[workbench] 已切换项目：{Path(path).name}")

    def _refresh_current_project(self) -> None:
        self.proj_sub.setText(Path(self.active_project).name)
        if self.pool_panel is not None and hasattr(self.pool_panel, "refresh_all"):
            self.pool_panel.refresh_all()
        self.tasks_panel.refresh_all()
        self.stages_panel.refresh_all()
        self.usage_panel.refresh_all()
        self.files_panel.refresh_tree()
        self.memory_panel.refresh_all()
        self.settings_panel.refresh_all()

    def closeEvent(self, event) -> None:
        if self.stages_panel.job is not None:
            self._close_retry.stop()
            QMessageBox.information(self, "阶段仍在运行", "请等待当前阶段结束后关闭工作台。")
            event.ignore()
            return
        jobs = self.findChildren(QThread)
        if any(job.isRunning() for job in jobs):
            self.statusBar().showMessage("正在等待后台任务结束后关闭")
            if not self._close_retry.isActive():
                self._close_retry.start()
            event.ignore()
            return
        self._close_retry.stop()
        super().closeEvent(event)


class WorkerExitGuard(QObject):
    """Keep the widgets and their queued completion slots alive during app.quit()."""
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.setInterval(100)
        self.retry.timeout.connect(app.quit)
        app.installEventFilter(self)

    def workers(self):
        # Only application jobs. WebEngine owns its internal threads.
        kinds = {"WorkspaceScanJob", "MemoryQueryJob", "StageJob", "SingleRunJob",
                 "WebSingleRunJob", "WebStageRunJob"}
        for window in self.app.topLevelWidgets():
            for job in window.findChildren(QThread):
                if type(job).__name__ in kinds and job.isRunning():
                    yield job

    def eventFilter(self, obj, event):
        if obj is self.app and event.type() == QEvent.Type.Quit and any(self.workers()):
            event.ignore()
            if not self.retry.isActive():
                self.retry.start()
            return True
        return False


def main(start_services=None) -> int:
    wake_event = None
    if sys.platform == "win32":
        import hashlib
        import win32api
        import win32event
        import winerror
        from PySide6.QtCore import QObject, QWinEventNotifier, Slot
        from shiboken6 import VoidPtr

        mode = next((arg for arg in ("--native", "--v5-web") if arg in sys.argv), "v6")
        identity = str(APP_DIR.resolve()).casefold() + "|" + mode
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        # An auto-reset event also remembers clicks made before Qt starts its event loop.
        wake_event = win32event.CreateEvent(None, False, False, "Local\\PersonalWorkbench-" + key)
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            win32event.SetEvent(wake_event)
            return 0

    if start_services is not None:
        start_services()
    from display_preferences import room_graphics_args
    sys.argv.extend(room_graphics_args())
    app = QApplication(sys.argv)
    settings = QSettings("PersonalWorkbench", "DesktopV5")
    theme = str(settings.value("theme", "light") or "light")
    app.setStyleSheet(get_theme_qss(theme) if theme else CLEAN_LIGHT_QSS)
    win = None
    if "--native" not in sys.argv and "--v5-web" not in sys.argv:
        try:
            from v6_window import WorkbenchV6Window
            win = WorkbenchV6Window(WORKBENCH_ROOT)
        except ImportError as exc:
            print(f"V6 WebEngine host unavailable, falling back: {exc}", file=sys.stderr)
    elif "--v5-web" in sys.argv:
        try:
            from web_shell import WebShellWindow
            win = WebShellWindow(WORKBENCH_ROOT, WorkbenchMainWindow)
        except ImportError as exc:
            print(f"WebEngine unavailable, using native workbench: {exc}", file=sys.stderr)
    if win is None:
        win = WorkbenchMainWindow()
    if wake_event is not None:
        class WindowActivation(QObject):
            @Slot()
            def restore(self):
                if hasattr(win, "usage_tray"):
                    win.usage_tray.restore()
                else:
                    if win.isMinimized():
                        win.showNormal()
                    win.show()
                    win.raise_()
                    win.activateWindow()

        activation = WindowActivation(win)
        notifier = QWinEventNotifier(VoidPtr(int(wake_event)), activation)
        notifier.activated.connect(activation.restore)
    guard = WorkerExitGuard(app)
    win.show()
    result = app.exec()
    # exit(code) can skip the Quit event. Parent widgets must outlive their jobs.
    app.removeEventFilter(guard)
    for job in guard.workers():
        job.wait()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
