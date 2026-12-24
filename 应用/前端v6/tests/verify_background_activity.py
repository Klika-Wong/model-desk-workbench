"""Live Qt window, temporary projects, delayed PowerShell and an offline ACP permission."""
import os
import sys
import time
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS","--disable-gpu")
import verify_project_navigation as ui
from PySide6.QtWidgets import QMessageBox
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "桌面程序"))
import v6_window


def check(window, root):
    ui.view = window.view
    ui.until("!!document.querySelector('.workspace-content')")
    service = window.server.app.state.service
    tray = window.usage_tray
    terminal = service.context()["terminal"]
    other = root / "示例项目"
    other.mkdir()
    chat = service.context(other)["agy"]
    chat.session = "test-session"
    chat.state.update(phase="ready", model="fixture", models=[dict(id="fixture")])
    with patch.object(tray.icon,"isSystemTrayAvailable",return_value=True), patch.object(tray,"notify") as notify, \
            patch.object(chat,"send") as send, patch("antigravity_acp.check_personal_route"):
        terminal.execute("default", "for ($i=0; $i -lt 300 -and !(Test-Path go.txt); $i++) { Start-Sleep -Milliseconds 100 }; Set-Content proof.txt done")
        pid = terminal.sessions["default"]["proc"].pid
        assert service.has_running()
        ui.until("document.querySelector('.running-task')?.textContent.includes('PowerShell')")
        window.close()
        ui.wait(200)
        assert not window.isVisible() and window.server.thread.is_alive() and not window._closing
        assert tray.activity_timer.isActive() and len(tray.active_rows) == 1
        assert not service.prepare_exit()
        chat.action("prompt",dict(session=chat.session,model="fixture",text="fixture request"))
        chat.incoming(dict(method="session/request_permission", id=42, params=dict(sessionId=chat.session,
            toolCall=dict(kind="execute",toolCallId="task",title="读取示例文件"),
            options=[dict(optionId="one", name="Allow",kind="allow_once")])))
        ui.wait(1800)
        assert len(tray.active_rows) == 2 and tray.waiting and "待授权" in tray.icon.toolTip()
        assert "待授权" in notify.call_args.args[0]
        tray.restore()
        ui.until("document.querySelectorAll('.running-task').length===2")
        assert ui.js("Array.from(document.querySelectorAll('.running-task')).every(x=>x.offsetHeight>0 && x.scrollWidth<=x.clientWidth+1)")
        if len(sys.argv) > 2:
            from PySide6.QtCore import QRect
            ui.wait(300)
            height = int(ui.js("document.querySelector('.running-tasks').getBoundingClientRect().bottom"))
            assert window.view.grab(QRect(0,0,980,height+5)).save(sys.argv[2])
        assert terminal.sessions["default"]["proc"].pid == pid and terminal.status("default")["running"]
        window.close()
        tray.activity_button.click()
        ui.until("document.querySelector('.pending-list')?.textContent.includes('读取示例文件')")
        ui.js("document.querySelector('.pending-list .primary').click()")
        ui.until("document.querySelector('.pending-list')?.textContent.includes('撤回本任务授权')")
        assert send.call_args.kwargs["id"] == 42
        with patch.object(QMessageBox, "question",return_value=QMessageBox.StandardButton.No) as question:
            tray.exit_workbench()
            question.assert_called_once()
            assert window.isVisible() and not window._closing
        window.close()
        assert not window.isVisible() and chat.progress()["granted"]
        (root/"go.txt").touch()
        terminal.wait("default", timeout=8)
        assert (root/"proof.txt").read_text().strip() == "done"
        chat.update(dict(sessionUpdate="agent_message_chunk",content=dict(text="done")))
        chat.finished(dict(stopReason="end_turn"))
        ui.wait(1800)
        assert not tray.active_rows and not service.has_running()
        tray.restore()
        ui.until("document.querySelector('.permission-notice')?.textContent.includes('已收到回复')")
        assert not chat.progress()["granted"]
        print("PASS: two live jobs, close to tray, delayed approval, same PID, terminal proof, restore and completion", flush=True)


if __name__=="__main__":
    app = ui.QApplication([])
    dist = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory() as folder, patch.object(v6_window.WorkbenchV6Window,"_connect_projects"), \
            patch.object(v6_window,"ServerHandle",side_effect=lambda project, **kw:
                         ui.ServerHandle(project,dist_dir=dist,hosts_override={},**(kw|{"desktop_chat":False}))):
        project = Path(folder) / "终端测试"
        project.mkdir()
        window = v6_window.WorkbenchV6Window(project)
        window.resize(980,680)
        window.show()
        try:
            check(window,project)
            window.close()
            deadline=time.monotonic()+10
            while window.isVisible() and time.monotonic()<deadline:
                ui.wait(60)
            assert not window.isVisible() and not window.server.thread.is_alive()
            assert not window.usage_tray.activity_timer.isActive()
            print("PASS: idle close still saves and exits",flush=True)
        finally:
            window.server.stop()
