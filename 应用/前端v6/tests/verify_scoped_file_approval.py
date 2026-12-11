"""Exercise the scoped ACP read on the selected project's Qt page. Only the native peer is a fixture."""
import os,sys,uuid
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS","--disable-gpu")
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtCore import QUrl

core=Path(sys.argv[1]).resolve()
sys.path.insert(0,str(core))
sys.path.insert(0,str(core.parent/"前端v6/tests"))
import verify_project_navigation as ui
from v6_server import ServerHandle
from windows_project_scope import required
owner,work,sibling=(Path(s).resolve() for s in sys.argv[2:5])
assert required(owner,work)
app=QApplication([])
server=ServerHandle(owner,dist_dir=core.parent/"前端v6/dist",hosts_override={})
chat=server.app.state.service.context(owner)["agy"]
file=sibling/("wb-review-"+uuid.uuid4().hex+".txt")
with file.open("x",encoding="utf8") as output: output.write("Fixture for approved read")
view=QWebEngineView();ui.view=view;view.resize(1500,960);view.show()
server.start()
try:
    view.load(QUrl(f"http://127.0.0.1:{server.port}/?"+urlencode({"nonce":server.auth_nonce})))
    ui.until("!!document.querySelector('.hub-path')")
    ui.until("document.querySelector('.hub-path').textContent.endsWith("+__import__("json").dumps(owner.name)+")")
    ui.until("!document.querySelector('.permission-notice')")
    with chat.lock:
        chat.session="isolated-acceptance-"+uuid.uuid4().hex
        chat.scoped=True;chat.workdir=str(work)
        chat.state.update(phase="running",model="")  # no model is credited for the fixture
    with patch.object(chat,"send") as outbound:
        chat.incoming(dict(id=31,method="fs/read_text_file",params=dict(sessionId=chat.session,path=str(file))))
        ui.until("!!document.querySelector('.permission-notice button')")
        ui.js("document.querySelector('.permission-notice button[aria-expanded=false]')?.click()")
        ui.until("document.querySelector('.pending-list')?.textContent.includes('读取文件一次')")
        assert str(work) in ui.js("document.querySelector('.pending-list').textContent")
        assert str(file) in ui.js("document.querySelector('.pending-list').textContent")
        outbound.assert_not_called()
        if len(sys.argv)>5: assert view.grab().save(sys.argv[5])
        ui.js("Array.from(document.querySelectorAll('.pending-list button')).find(b=>b.textContent.includes('允许一次')).click()")
        ui.until("!document.querySelector('.permission-notice')")
        outbound.assert_called_once_with(id=31,result=dict(content="Fixture for approved read"))
        chat.incoming(dict(id=32,method="fs/read_text_file",params=dict(sessionId=chat.session,path=str(file))))
        ui.until("!!document.querySelector('.permission-notice button')")
        ui.js("document.querySelector('.permission-notice button[aria-expanded=false]')?.click()")
        ui.until("!!document.querySelector('.pending-list button')")
        ui.js("Array.from(document.querySelectorAll('.pending-list button')).find(b=>b.textContent.includes('拒绝一次')).click()")
        ui.until("!document.querySelector('.permission-notice')")
        assert outbound.call_count==2 and "error" in outbound.call_args.kwargs
    print("Project page: new request visible, exact file approved once, second request required, denied without data.")
finally:
    view.close();server.stop();file.unlink(missing_ok=True)

