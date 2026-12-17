"""Reopen a disposable project after its own desktop process exits without cleanup."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import verify_desktop_settings as desktop


def window_check(mode, project, dist):
    ui = desktop.ui
    window_module = desktop.v6_window
    app = ui.QApplication([])
    with patch.object(window_module, "ServerHandle", side_effect=lambda root, **kw:
                      ui.ServerHandle(root, dist_dir=dist, hosts_override={}, **(kw | {"desktop_chat": False}))), \
            patch.object(window_module.WorkbenchV6Window, "_connect_projects"):
        window = window_module.WorkbenchV6Window(project)
        window.setAttribute(desktop.Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        ui.view = window.view
        ui.until("!!document.querySelector('.rail-settings')")
        ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
        ui.until("document.querySelector('.save-status')?.disabled === false")
        folders = "document.querySelectorAll('.react-flow__node-folder[data-id^=folder-]').length"
        if mode in ("edit","drag"):
            assert ui.js(folders) == 0
            ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
            assert ui.js(folders) == 1
            ui.wait(180)
            if mode == "drag":
                ui.js("""window.folder=document.querySelector('.react-flow__node-folder[data-id^=folder-]');
                    window.xPosition=()=>new DOMMatrix(getComputedStyle(folder).transform).m41;
                    const rect=document.querySelector('.react-flow__pane').getBoundingClientRect();
                    window.moveFolder=(type,dx)=>{
                      const e=new MouseEvent(type,{view:window,bubbles:true,cancelable:true,buttons:1,
                        clientX:rect.left+rect.width/2+dx,clientY:rect.top+rect.height/2});
                      (type==='mousedown'?folder.querySelector('strong'):window).dispatchEvent(e);
                    }; moveFolder('mousedown',0)""")
                initial = ui.js("xPosition()")
                for i in range(1,33):
                    ui.js(f"moveFolder('mousemove',{3*i})")
                    ui.wait(35)
                assert ui.js("xPosition()") > initial + 10, "Folder did not move during drag"
                (project / "starting-x.txt").write_text(str(initial))
            os._exit(47)
        try:
            assert ui.js(folders) == 1, "Edited folder missing after abrupt exit and reopen"
            if mode == "reopen-drag":
                x = ui.js("new DOMMatrix(getComputedStyle(document.querySelector('.react-flow__node-folder[data-id^=folder-]')).transform).m41")
                assert x > float((project / "starting-x.txt").read_text()), "All drag progress lost on abrupt exit"
        finally:
            window.close()
            for _ in range(100):
                if not window.isVisible():
                    break
                ui.wait(50)
            window.server.stop()


if __name__ == "__main__":
    if len(sys.argv) == 4:
        window_check(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        dist = Path(sys.argv[1]).resolve()
        for edit, reopen in (("edit","reopen"), ("drag","reopen-drag")):
            with TemporaryDirectory() as folder:
                for mode, expected in ((edit, 47), (reopen, 0)):
                    child = subprocess.run([sys.executable, __file__, mode, folder, str(dist)], timeout=45)
                    assert child.returncode == expected, (mode, child.returncode)
        print("Passed: created folder and in-progress drag recovered in new desktop processes.")
