"""Personal Workbench — Clean, Codex-inspired Native PySide6 Desktop App (v3.1)."""
from __future__ import annotations

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
WORKBENCH_ROOT = APP_DIR.parent
CORE_DIR = WORKBENCH_ROOT / "协作核心"
for p in (str(APP_DIR), str(CORE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from panels_files import FilesAndRulesPanel  # noqa: E402
from panels_memory_clean import MemoryCleanPanel  # noqa: E402
from panels_settings import SettingsAndMorePanel  # noqa: E402
from panels_tasks_clean import TasksCleanPanel  # noqa: E402
from panels_usage import UsageCalendarPanel  # noqa: E402
from styles import CLEAN_LIGHT_QSS  # noqa: E402
import worktree_runner  # noqa: E402


class WorkbenchMainWindow(QMainWindow):
    """Calm, spacious, Codex-inspired native desktop workbench."""

    PAGE_TITLES = ("任务", "用量日历", "项目文件", "记忆", "设置与更多")

    def __init__(self, initial_root: Path | None = None):
        super().__init__()
        self.workbench_root = (initial_root or WORKBENCH_ROOT).resolve()
        self.active_project = str(self.workbench_root)
        self.setWindowTitle("个人中台")
        self.resize(1240, 800)
        self._build_ui()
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

        # Left Graphite Sidebar (224px, Codex-style)
        sidebar = QFrame()
        sidebar.setObjectName("SideBar")
        sidebar.setFixedWidth(224)
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(12, 16, 12, 14)
        sb.setSpacing(10)

        brand = QLabel("个人中台")
        brand.setObjectName("BrandTitle")
        sb.addWidget(brand)

        # Primary 4 views
        self.nav_buttons: list[QPushButton] = []
        nav_items = [
            "任务",
            "用量日历",
            "项目文件",
            "记忆",
        ]
        for idx, label in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.clicked.connect(lambda _c=False, i=idx: self._switch_page(i))
            sb.addWidget(btn)
            self.nav_buttons.append(btn)

        sb.addSpacing(10)
        proj_head = QHBoxLayout()
        proj_head.addWidget(QLabel("项目文件夹"))
        add_btn = QPushButton("+ 添加")
        add_btn.setObjectName("SideActionBtn")
        add_btn.clicked.connect(self._add_root_dialog)
        proj_head.addStretch()
        proj_head.addWidget(add_btn)
        sb.addLayout(proj_head)

        self.roots_list = QListWidget()
        self.roots_list.itemClicked.connect(self._on_root_switched)
        sb.addWidget(self.roots_list, 1)

        # Bottom low-frequency entry: Settings & More
        settings_btn = QPushButton("⚙  设置与更多")
        settings_btn.setObjectName("NavBtn")
        settings_btn.clicked.connect(lambda: self._switch_page(4))
        sb.addWidget(settings_btn)
        self.nav_buttons.append(settings_btn)

        root_lay.addWidget(sidebar)

        # Right Workspace Area (Clean light #f8f9fb)
        right = QWidget()
        r_lay = QVBoxLayout(right)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(0)

        topbar = QFrame()
        topbar.setObjectName("TopBar")
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(20, 12, 20, 12)
        self.page_title = QLabel("任务")
        self.page_title.setObjectName("PageTitle")
        self.proj_sub = QLabel(self.workbench_root.name)
        self.proj_sub.setObjectName("Muted")
        self.brain_pill = QLabel("主脑：Gemini 4 · medium")
        self.brain_pill.setObjectName("StatusPill")
        tb.addWidget(self.page_title)
        tb.addSpacing(10)
        tb.addWidget(self.proj_sub)
        tb.addStretch()
        tb.addWidget(self.brain_pill)
        r_lay.addWidget(topbar)

        self.stack = QStackedWidget()
        self.tasks_panel = TasksCleanPanel(self.get_active_project)
        self.usage_panel = UsageCalendarPanel(self.get_active_project)
        self.files_panel = FilesAndRulesPanel(self.get_active_project)
        self.memory_panel = MemoryCleanPanel(self.get_active_project)
        self.settings_panel = SettingsAndMorePanel(self.get_active_project, on_brain_changed=self._update_brain)

        for p in (self.tasks_panel, self.usage_panel, self.files_panel, self.memory_panel, self.settings_panel):
            self.stack.addWidget(p)
        r_lay.addWidget(self.stack, 1)

        root_lay.addWidget(right, 1)
        self._switch_page(0)

    def _update_brain(self, text: str) -> None:
        self.brain_pill.setText(f"主脑：{text}")

    def _switch_page(self, idx: int) -> None:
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
            self.active_project = p
            self._refresh_current_project()

    def _refresh_current_project(self) -> None:
        self.proj_sub.setText(Path(self.active_project).name)
        self.tasks_panel.refresh_all()
        self.usage_panel.refresh_all()
        self.files_panel.refresh_tree()
        self.memory_panel.refresh_all()
        self.settings_panel.refresh_all()


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(CLEAN_LIGHT_QSS)
    win = WorkbenchMainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
