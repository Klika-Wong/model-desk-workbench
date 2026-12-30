"""Exercise the API key form in Qt without storing credentials or contacting a provider."""
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import verify_project_navigation as ui
from PySide6.QtCore import QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication


def verify():
    dist = Path(__file__).resolve().parents[1] / "dist"
    with tempfile.TemporaryDirectory(prefix="workbench-key-ui-") as folder:
        handle = ui.ServerHandle(Path(folder), dist_dir=dist, hosts_override={})
        service = handle.app.state.service
        dispatch = service.dispatch
        hosts = [dict(id=name, label=name, sources=[dict(id="env", label="Example source")],
                      mode="off", source="") for name in ("Gemini CLI", "Claude Code")]
        writes = []
        marker = str(uuid4())
        def route(method, path, query, data):
            if path == "network/settings" and method == "GET":
                return dict(settings=dict(mode="system", port=7897, gateway=False), gateway_url="http://127.0.0.1:18779")
            if path != "network/harness-keys":
                return dispatch(method, path, query, data)
            if method == "POST":
                host = next(item for item in hosts if item["id"] == data["host"])
                writes.append((host["id"], data["mode"], data.get("source"), data.get("key") == marker))
                host.update(mode=data["mode"], source=data.get("source", ""))
            return {"hosts": hosts}
        service.dispatch = route
        app = QApplication.instance() or QApplication([])
        ui.view = QWebEngineView()
        ui.view.resize(1100, 750)
        ui.view.show()
        handle.start()
        try:
            ui.view.load(QUrl(f"http://127.0.0.1:{handle.port}/?" + urlencode({"nonce": handle.auth_nonce})))
            ui.until("!!document.querySelector('[data-workspace=\"2\"]')")
            ui.js("document.querySelector('[data-workspace=\"2\"]').click()")
            ui.until("!!document.querySelector('.usage-workspace > nav.atlas-nav')")
            ui.js("[...document.querySelectorAll('.usage-workspace > nav.atlas-nav > button')].find(b=>b.textContent==='网关与代理').click()")
            ui.until("!!document.querySelector('.settings-index button:last-child')")
            ui.js("document.querySelector('.settings-index button:last-child').click()")
            ui.until("document.querySelectorAll('.harness-keys select').length === 2")
            ui.js("""window.choose=(i,value)=>{const s=document.querySelectorAll('.harness-keys select')[i];
                s.value=value;s.dispatchEvent(new Event('change',{bubbles:true}))};
                window.saveKey=()=>document.querySelector('.harness-keys .primary').click()""")
            ui.js("choose(1,'auto')")
            ui.until("document.querySelectorAll('.harness-keys select').length === 3")
            assert not writes
            ui.js("saveKey()")
            ui.until("!!document.querySelector('.harness-keys [role=status]')")
            assert writes == [("Gemini CLI","auto","env",False)]
            def enter_key():
                ui.js("choose(1,'manual')")
                ui.until("!!document.querySelector('.harness-keys input[type=password]')")
                ui.js("""var input=document.querySelector('.harness-keys input');
                  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,'%%');
                  input.dispatchEvent(new Event('input',{bubbles:true}));""".replace("%%", marker))
                ui.until("!document.querySelector('.harness-keys .primary').disabled")
            enter_key()
            ui.js("choose(0,'Claude Code')")
            ui.until("!document.querySelector('.harness-keys input')")
            ui.js("choose(0,'Gemini CLI')")
            ui.until("document.querySelectorAll('.harness-keys select')[1].value==='auto'")
            assert len(writes) == 1
            enter_key()
            ui.js("saveKey()")
            ui.until("document.querySelector('.harness-keys input').value==='' && document.querySelector('.harness-keys .primary').disabled")
            assert writes[-1] == ("Gemini CLI","manual",None,True)
            assert not ui.js("document.body.innerText.includes('" + marker + "')")
            ui.js("choose(1,'off')")
            assert len(writes) == 2
            ui.js("saveKey()")
            ui.until("!!document.querySelector('.harness-keys [role=status]')")
            assert writes[-1] == ("Gemini CLI","off",None,False)
            assert all(h["mode"]=="off" for h in hosts)
            print("Qt form: explicit save, source selection, manual entry, host isolation and unbinding passed")
        finally:
            ui.view.close()
            handle.stop()
            app.processEvents()


if __name__ == "__main__":
    verify()
