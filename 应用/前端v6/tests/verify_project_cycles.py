"""Offscreen project navigation with synthetic chat drafts and real SSE streams."""
import sys, time, json, tempfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

dist = Path(sys.argv[1]).resolve()
sys.path.insert(0,str(dist.parent/"tests"))
import verify_project_navigation as ui
from test_desktop_memory_view import MemoryViewTests
from v6_store import V6Store
from workbench_resources import ResourceMonitor

def chat(expected, draft=""):
    ui.js("""document.querySelector('[aria-controls=project-chat]').click()""")
    ui.until("!!document.querySelector('#project-chat textarea')")
    actual=ui.js("document.querySelector('#project-chat textarea').value")
    assert actual == expected, ("draft mismatch", len(actual), len(expected))
    if draft:
        ui.js("""{const draft=document.querySelector('#project-chat textarea');
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(draft,%s);
            draft.dispatchEvent(new Event('input',{bubbles:true}));}""" % json.dumps(draft))
        ui.wait(100)
    ui.js("document.querySelector('.project-chat-heading button').click()")
    ui.wait(100)

def switch(i):
    label=f"Temp{i}"
    ui.js("""Array.from(document.querySelectorAll('.rail-projects .directory-select'))
        .find(button=>button.querySelector('strong')?.textContent===%s).click()""" % json.dumps(label))
    ui.until("""!document.querySelector('.main-stack').inert &&
        document.querySelector('.hub-path')?.textContent.endsWith(%s)""" % json.dumps(label))
    ui.wait(340)
    assert service.active_project == roots[i]

def canvas():
    ui.js("""document.querySelector('[data-workspace="3"]').click()""")
    ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
    ui.js("""Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='画布'&&b.offsetWidth&&!b.disabled).click()""")
    ui.until("!!document.querySelector('.react-flow__node-memory')")
    ui.wait(450)
    assert 0 < ui.js("document.querySelectorAll('.studio-layers [title]').length") < 100
    ui.js("""document.querySelector('[data-workspace="0"]').click()""")
    ui.until("!document.querySelector('.react-flow') && !!document.querySelector('.hub-path')")

def snapshot(n):
    resources=ResourceMonitor(renderer_pids=[view.page().renderProcessPid()]).snapshot()
    status=service.cache_status()
    with service.lock:
        subscribers=sum(len(x["bus"].clients) for x in service.projects.values())
    print(json.dumps(dict(switches=n,elapsed=round(time.monotonic()-start,1),cached=status["cached"],
        reclaimed=status["reclaimed_total"],subscribers=subscribers,profile=resources["profile"],
        dom=ui.js("document.querySelectorAll('*').length"),
        private=resources['private_mb'],renderer=resources['groups']['renderer']['private_mb'],
        host=resources['groups']['host']['private_mb'])),flush=True)
    assert status["cached"]<=6 and subscribers<=2
    assert resources['groups']['renderer']['count']==1
    assert resources["private_mb"]<850

app = ui.QApplication([])
cycles=int(sys.argv[2])
pause=int(sys.argv[3]) if len(sys.argv)>3 else 0
with tempfile.TemporaryDirectory(prefix="life-qt-") as directory, \
        patch("workspace_hub.import_desktop_projects",new=lambda *_:None), \
        patch("project_setup.setup",new=lambda *_:{}), \
        patch("v6_server.recover_stage_context",new=lambda *_:None):
    roots = [Path(directory).resolve() / f"Temp{i}" for i in range(8)]
    for root in roots:
        root.mkdir()
        if root!=roots[0]:
            ui.add_workspace_root(roots[0],root)
    if cycles>1:
        fixture=MemoryViewTests()
        fixture.store=V6Store(roots[0],hosts_override={})
        fixture.seed(1200)
        del fixture
    handle=ui.ServerHandle(roots[0],dist_dir=dist,hosts_override={},sessions_root=Path(directory)/"sessions")
    service=handle.app.state.service
    view=ui.view=ui.QWebEngineView()
    view.resize(1280,780)
    view.show()
    handle.start()
    start=time.monotonic()
    try:
        view.load(ui.QUrl(f"http://127.0.0.1:{handle.port}/?"+urlencode(dict(nonce=handle.auth_nonce))))
        ui.until("document.querySelectorAll('.rail-projects .directory-select').length===8 && !!document.querySelector('.hub-path')")
        for i in range(cycles):
            for j in range(1,8):
                switch(j)
                if j==1 and i==0:chat("", "draft-1")
                if j==2 and i==0:chat("")
                if pause:ui.wait(pause)
            switch(0)
            if cycles>1:canvas()
            if pause:ui.wait(pause)
            snapshot((i+1)*8)
        service.dispatch("POST","machine/reclaim",{}, {})
        assert str(roots[1]) not in service.projects
        switch(1)
        chat("draft-1")
        print("PASS isolated draft reopen after reclamation",flush=True)
    finally:
        view.close()
        view.setUrl(ui.QUrl("about:blank"))
        ui.wait(250)
        handle.stop()
        assert not handle.thread.is_alive()
