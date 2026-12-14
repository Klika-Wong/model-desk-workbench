"""Navigate between V6 and the native settings without leaving the selected page."""
import json
import os
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
import verify_project_navigation as ui
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QPushButton, QStatusBar

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "桌面程序"))
from first_use_settings import FirstUseDialog
import v6_window


def check(window, theme_updates):
    ui.view = window.view
    deadline = time.monotonic() + 10
    while not window._usage_page_ready and time.monotonic() < deadline:
        ui.wait(50)
    assert window._usage_page_ready, "Desktop page did not finish loading"
    ui.until("!!document.querySelector('.rail-settings')")
    page = ui.js("location.href")
    assert not window.findChildren(QStatusBar)
    assert not ui.js("!!document.querySelector('footer.status-bar')")
    ui.js("document.querySelector('.rail-settings').click()")
    ui.wait(200)
    dialog = window.findChild(FirstUseDialog)
    assert dialog is not None and dialog.isVisible()
    dialog.navigation.setCurrentRow(1)
    assert dialog.navigation.currentItem().text() == "登记与连接"
    dialog.accept()
    ui.wait(100)
    assert ui.js("location.href") == page
    settings = window.connection_settings
    settings.preferences = QSettings(str(window.project / "test-diagnostics.ini"), QSettings.Format.IniFormat)
    settings.acknowledged.clear()
    settings.toggle.blockSignals(True)
    settings.toggle.setChecked(True)
    settings.toggle.blockSignals(False)
    settings.record_error("连接测试 A", "示例")
    settings.record_error("连接测试 B", "示例")
    ui.until("document.querySelector('.rail-health.online .health-errors')?.textContent.includes('2')")
    ui.js("document.querySelector('.rail-health').click()")
    ui.wait(150)
    assert window.connection_settings.dialog.isVisible()
    assert settings.error_view.toPlainText()
    settings.mark_read.click()
    ui.until("!document.querySelector('.rail-health .health-errors')")
    assert settings.error_view.toPlainText()
    settings.record_error("连接测试 C", "示例")
    ui.until("document.querySelector('.rail-health.online .health-errors')?.textContent.includes('1')")
    window.connection_settings.dialog.close()
    for width in (1440, 980):
        window.resize(width, 680)
        ui.wait(120)
        for selector in (".health-label", ".health-errors"):
            ui.until(f"document.querySelector('{selector}').getBoundingClientRect().width > 0")
        for selector in (".rail-settings", ".rail-health"):
            bounds = json.loads(ui.js(
                f"JSON.stringify(document.querySelector('{selector}').getBoundingClientRect())"))
            assert 0 <= bounds["left"] and bounds["right"] <= width and bounds["height"] >= 24
        assert ui.js("document.querySelector('.workspace-content').getBoundingClientRect().bottom >= innerHeight - 1")
    window.usage_tray.findChild(QPushButton, "details").click()
    ui.until("document.querySelector('select[aria-label=项目范围]')?.value === ''")
    with patch.object(window.page, "runJavaScript"), patch.object(v6_window.QMessageBox, "warning") as timeout_warning:
        continued = []
        window._save_page(lambda: continued.append(True))
        deadline = time.monotonic() + 17
        while window._saving_page and time.monotonic() < deadline:
            ui.wait(100)
        assert not window._saving_page and window.view.isEnabled()
        assert timeout_warning.called and not continued
    initial = ui.js("document.documentElement.dataset.theme")
    theme_updates.clear()
    ui.wait(3400)
    assert not theme_updates, f"{len(theme_updates)} idle title updates in 3.4 s"
    for expected in ("light" if initial == "dark" else "dark", initial):
        ui.js("document.querySelector('button[title=切换主题]').click()")
        deadline = time.monotonic() + 1
        while window.workbench_theme != expected and time.monotonic() < deadline:
            ui.wait(20)
        assert window.workbench_theme == expected
    theme_updates.clear()
    window.view.reload()
    ui.until("!!document.querySelector('.rail-settings')")
    deadline = time.monotonic() + 2
    while initial not in theme_updates and time.monotonic() < deadline:
        ui.wait(20)
    assert initial in theme_updates
    ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
    ui.until("document.querySelector('.save-status')?.disabled === false")
    ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
    ui.wait(70)
    loaded = []
    window.view.loadFinished.connect(loaded.append)
    window._save_page(window.view.reload)
    deadline = time.monotonic() + 5
    while (window._saving_page or not loaded) and time.monotonic() < deadline:
        ui.wait(40)
    assert not window._saving_page and loaded[-1]
    ui.until("!!document.querySelector('.rail-settings')")
    from v6_store import V6Store
    assert V6Store(window.project, hosts_override={}).get_value("canvas", {}).get("nodes")
    ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
    ui.until("document.querySelector('.save-status')?.disabled === false")
    service = window.server.app.state.service
    dispatch = service.dispatch
    def reject_canvas(method, path, query, data):
        if path == "memory/canvas":
            raise ValueError("测试保存失败")
        return dispatch(method, path, query, data)
    with patch.object(service, "dispatch", reject_canvas), patch.object(v6_window.QMessageBox, "warning") as warning:
        ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
        ui.wait(70)
        window.close()
        deadline = time.monotonic() + 5
        while window._saving_page and time.monotonic() < deadline:
            ui.wait(40)
        assert window.isVisible() and not window._closing and warning.called
    print("Sidebar settings, diagnostics, error count, page continuity and bottom edge passed.")


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    app = ui.QApplication([])
    theme_updates = []
    apply_theme = v6_window.WorkbenchV6Window._title_theme
    def record_theme(window, theme):
        theme_updates.append(theme)
        apply_theme(window, theme)

    with TemporaryDirectory() as folder, \
            patch.object(v6_window, "ServerHandle", side_effect=lambda project, **kw:
                         ui.ServerHandle(project, dist_dir=dist, hosts_override={}, **(kw | {"desktop_chat": False}))), \
            patch.object(v6_window.WorkbenchV6Window, "_connect_projects"), \
            patch.object(v6_window.WorkbenchV6Window, "_title_theme", record_theme), \
            patch.object(FirstUseDialog, "scan"):
        window = v6_window.WorkbenchV6Window(Path(folder))
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        try:
            check(window, theme_updates)
        finally:
            window.close()
            deadline = time.monotonic() + 10
            while window.isVisible() and time.monotonic() < deadline:
                ui.wait(50)
            assert not window.isVisible() and not window.server.thread.is_alive()
            assert not window.usage_tray.timer.isActive() and not window.usage_tray.icon.isVisible()

        from v6_store import V6Store
        nodes = V6Store(Path(folder), hosts_override={}).get_value("canvas", {}).get("nodes", [])
        assert len([node for node in nodes if node["id"].startswith("folder-")]) == 2
