"""Real Qt renderer, loopback API and isolated project cache. Pass the built dist directory."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
sys.path.insert(0,str(Path(sys.argv[1]).resolve().parent / "tests"))
import verify_project_navigation as ui
from PySide6.QtCore import QSettings
from PySide6.QtGui import QPixmapCache

sys.path.insert(0, str(Path(sys.argv[1]).resolve().parents[1] / "桌面程序"))
import v6_window
from usage_tray import UsageTray


def wait_for(condition, message, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        ui.wait(60)
    raise AssertionError(message)


import json
from workbench_resources import ResourceMonitor
from v6_store import V6Store
from test_desktop_memory_view import MemoryViewTests

def check(window, base):
    ui.view = window.view
    ui.until("!!document.querySelector('.hub-path')")
    window.resize(1280,820)
    service=window.server.app.state.service
    chat=service.context()["agy"]
    pages=[]
    original=service.dispatch
    def observe(method, path, q, data):
        result=original(method,path,q,data)
        if path=="agy/state":
            pages.append((len(result["messages"]),len(json.dumps(result,ensure_ascii=False).encode())))
        return result
    service.dispatch=observe
    def sample(tag):
        reading=ResourceMonitor(renderer_pids=[window.page.renderProcessPid()]).snapshot()
        print(json.dumps(dict(tag=tag,private=reading['private_mb'],renderer=reading['groups']['renderer']['private_mb'],
            host=reading['groups']['host']['private_mb'],cache_limit=window.profile.httpCacheMaximumSize(),
            pixmap=QPixmapCache.cacheLimit(),animation=window.page.settings().imageAnimationPolicy().name,
            phase=str(window.page.lifecycleState()).split(".")[-1],latest=pages[-1] if pages else None)),flush=True)
    ui.wait(700)
    sample("home")
    initial_limit = QPixmapCache.cacheLimit()
    initial_animation = window.page.settings().imageAnimationPolicy()
    if "baseline" not in sys.argv:
        assert 0 < window.profile.httpCacheMaximumSize() <= 8 * 1024 * 1024
    with chat.lock:
        chat.state['messages']=[dict(role="agent" if i%2 else "user",text=f"Row-{i:04d} "+"text "*200)
                                 for i in range(800)]
    start=time.monotonic()
    ui.js("""document.querySelector('[aria-controls=project-chat]').click()""")
    ui.until("""document.querySelector('.agy-transcript')?.textContent.includes('Row-0799')""")
    ui.wait(200)
    count=ui.js("""document.querySelectorAll('.agy-transcript article').length""")
    print(json.dumps(dict(rows=count,load_ms=round(1000*(time.monotonic()-start))-200)),flush=True)
    sample("chat")
    if "baseline" not in sys.argv:
        assert count<=30 and pages[-1][0]<=30
        ui.js("document.querySelector('[data-history=older]').click()")
        ui.until("!!document.querySelector('[data-history=latest]')")
        assert ui.js("!document.querySelector('.agy-transcript').textContent.includes('Row-0799')")
        with chat.lock:
            chat.state['messages'].append(dict(role='agent',text='newest-reply'))
        ui.js("document.querySelector('[data-history=latest]').click()")
        ui.until("document.querySelector('.agy-transcript')?.textContent.includes('newest-reply')")
        ui.wait(4500)
        assert pages[-1][0]==0,pages[-1]
        sample("unchanged")
    ui.js("""{const box=document.querySelector('#project-chat textarea');
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(box,'local text');
        box.dispatchEvent(new Event('input',{bubbles:true}));}""")
    ui.wait(200)
    ui.js("document.querySelector('.project-chat-heading button').click()")
    ui.wait(250)
    for i in range(4):
        ui.js("""document.querySelector('[data-workspace="3"]').click()""")
        ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
        ui.js("""Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='画布'&&b.offsetWidth&&!b.disabled).click()""")
        ui.until("!!document.querySelector('.react-flow__node-memory')")
        ui.wait(550)
        ui.js("""document.querySelector('[data-workspace="0"]').click()""")
        ui.until("!document.querySelector('.react-flow') && !!document.querySelector('.hub-path')")
        ui.wait(250)
    sample("loaded")
    pid=window.page.renderProcessPid()
    window.hide()
    ui.wait(40000)
    sample("hidden40")
    ui.wait(50000)
    sample("hidden90")
    if "baseline" not in sys.argv:
        assert QPixmapCache.cacheLimit()<=2048
        assert window.page.settings().imageAnimationPolicy().name=="Disallow"
    t=time.monotonic()
    window.usage_tray.restore()
    wait_for(lambda:window.isVisible() and window.page.isVisible(),"restore failed")
    ui.js("""document.querySelector('[aria-controls=project-chat]').click()""")
    ui.until("""document.querySelector('.agy-transcript')?.textContent.includes('Row-0799')""")
    print(json.dumps(dict(restore_ms=round(1000*(time.monotonic()-t)))),flush=True)
    assert ui.js("document.querySelector('#project-chat textarea').value==='local text'")
    assert window.page.renderProcessPid()==pid
    assert QPixmapCache.cacheLimit()==initial_limit
    assert window.page.settings().imageAnimationPolicy()==initial_animation
    sample("restored")


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    assert (dist / "index.html").is_file(), "Pass a built V6 dist directory"
    app = ui.QApplication([])
    with tempfile.TemporaryDirectory(prefix="workbench-resources-") as folder, ExitStack() as stack:
        base = Path(folder).resolve()
        project = base / "CurrentFixture"
        project.mkdir()
        settings = QSettings(str(base / "preferences.ini"), QSettings.Format.IniFormat)
        for module in ("display_preferences", "connection_settings"):
            stack.enter_context(patch(module + ".QSettings", return_value=settings))
        stack.enter_context(patch("connection_settings.health.preference", return_value=base / "disabled"))
        stack.enter_context(patch("workspace_hub.import_desktop_projects"))
        stack.enter_context(patch("machine_status.harness_state", return_value=dict(
            enabled=False, installed=False, running=False)))
        stack.enter_context(patch("network_monitor.snapshot", return_value=dict(
            download=None, upload=None, proxy="direct", port=0, events=[])))
        stack.enter_context(patch.object(UsageTray, "refresh"))
        stack.enter_context(patch.object(v6_window.WorkbenchV6Window, "_connect_projects"))
        stack.enter_context(patch.object(v6_window, "ServerHandle", side_effect=lambda path, **kw:
            ui.ServerHandle(path, dist_dir=dist, hosts_override={}, sessions_root=base / "sessions",
                            **(kw | {"desktop_chat": False}))))
        fixture=MemoryViewTests()
        fixture.store=V6Store(project,hosts_override={})
        fixture.seed(1200)
        del fixture
        window = v6_window.WorkbenchV6Window(project)
        window.show()
        try:
            check(window, base)
        finally:
            window.close()
            try:
                wait_for(lambda: not window.isVisible() and not window.server.thread.is_alive(),
                         "Desktop service did not exit", 18)
            finally:
                window.server.stop()
