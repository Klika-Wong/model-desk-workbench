"""Navigate between V6 and the native settings without leaving the selected page."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
import verify_project_navigation as ui
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QStatusBar

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "桌面程序"))
from first_use_settings import FirstUseDialog
import v6_window


def check(window):
    ui.view = window.view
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
    print("Sidebar settings, diagnostics, error count, page continuity and bottom edge passed.")


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    app = ui.QApplication([])
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
            patch.object(v6_window, "ServerHandle", side_effect=lambda project, **kw:
                         ui.ServerHandle(project, dist_dir=dist, hosts_override={}, **kw)), \
            patch.object(v6_window, "publish_chat_bridge"), \
            patch.object(v6_window.WorkbenchV6Window, "_connect_projects"), \
            patch.object(FirstUseDialog, "scan"):
        window = v6_window.WorkbenchV6Window(Path(folder))
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        try:
            check(window)
        finally:
            window.close()
