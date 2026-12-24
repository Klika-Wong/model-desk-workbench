"""Send a session query only to the isolated workbench window, never broadcast."""
import ctypes
import json
from pathlib import Path
import sys
import time
from tempfile import TemporaryDirectory
from unittest.mock import patch
import verify_desktop_settings as desktop
ui = desktop.ui
v6_window = desktop.v6_window
from v6_store import V6Store


def run():
    app = ui.QApplication([])
    user32 = ctypes.windll.user32
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    dist = Path(sys.argv[1]).resolve()
    with TemporaryDirectory() as folder, \
            patch.object(v6_window, "ServerHandle", side_effect=lambda project, **kw:
                ui.ServerHandle(project, dist_dir=dist, hosts_override={}, **(kw | {"desktop_chat": False}))), \
            patch.object(v6_window.WorkbenchV6Window, "_connect_projects"):
        root = Path(folder)
        window = v6_window.WorkbenchV6Window(root)
        window.show()
        ui.view = window.view
        try:
            deadline = time.monotonic() + 10
            while not window._usage_page_ready and time.monotonic() < deadline:
                ui.wait(50)
            ui.until("!!document.querySelector('.rail-settings')")
            ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
            ui.until("document.querySelector('.save-status')?.disabled === false")
            ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
            ui.wait(40)
            hwnd = int(window.winId())
            def query(expected, count):
                started = time.monotonic()
                accepted = user32.SendMessageW(hwnd, 0x11, 0, 0)
                nodes = V6Store(root, hosts_override={}).get_value("canvas", {}).get("nodes", [])
                folders = sum(n['id'].startswith('folder-') for n in nodes)
                user32.SendMessageW(hwnd, 0x16, 0, 0)
                print(json.dumps(dict(accepted=accepted, folders=folders,
                    visible=window.isVisible(), seconds=round(time.monotonic()-started,3))), flush=True)
                assert accepted == expected and folders == count and window.isVisible()
                ui.wait(100)
                assert window.isVisible() and not window._closing
            query(1, 1)
            service = window.server.app.state.service
            dispatch = service.dispatch
            def reject(method, path, args, data):
                if path == 'memory/canvas':
                    raise ValueError('session save failure fixture')
                return dispatch(method, path, args, data)
            with patch.object(service, 'dispatch', reject):
                ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
                ui.wait(40)
                query(0, 1)
            query(1, 2)
            with patch.object(window.page, 'runJavaScript'):
                query(0, 2)
            assert not window._saving_page and window.view.isEnabled()
        finally:
            if window.isVisible():
                window.close()
                deadline = time.monotonic()+10
                while window.isVisible() and time.monotonic()<deadline:
                    ui.wait(50)
            window.server.stop()


if __name__ == '__main__':
    run()
