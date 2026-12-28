"""Offline retention benchmark. Run in a fresh Python process; only synthetic data.
Use python -B tests/verify_renderer_heap.py dist --rounds 12. No debugging port.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import urlencode


def track(ui, category, selector):
    code = f"""(() => {{
      const el = document.querySelector({json.dumps(selector)});
      if (!el) return false;
      (window.__fixtureRefs[{json.dumps(category)}] ??= []).push(new WeakRef(el));
      return true;
    }})()"""
    assert ui.js(code), category


def sample(ui, service, pid, index):
    from workbench_resources import ResourceMonitor
    assert ui.view.page().renderProcessPid() == pid
    ui.wait(220)
    before = ui.js('performance.memory.usedJSHeapSize')
    for _ in range(3):
        ui.js('gc()')
        ui.wait(70)
    data = json.loads(ui.js("""JSON.stringify({
        used: performance.memory.usedJSHeapSize,
        allocated: performance.memory.totalJSHeapSize,
        old_articles: (window.__fixtureRefs.transcript || []).reduce((n, ref) => {
          const el = ref.deref();
          return n + (el && !el.isConnected ? el.querySelectorAll("article").length : 0);
        }, 0),
        dom: document.querySelectorAll('*').length,
        retained: Object.fromEntries(Object.entries(window.__fixtureRefs).map(([key, refs]) =>
            [key, refs.filter(r=>r.deref()).length])),
        detached: Object.fromEntries(Object.entries(window.__fixtureRefs).map(([key, refs]) =>
            [key, refs.filter(r=>r.deref()?.isConnected===false).length])),
        resources: performance.getEntriesByType('resource').length
    })"""))
    tree = ResourceMonitor(renderer_pids=[pid]).snapshot()
    data.update(cycle=index, before_gc=before, renderer_private_mib=tree['groups']['renderer']['private_mb'],
                current_streams=len(service.context()['bus'].clients))
    print(json.dumps(data), flush=True)
    assert data['current_streams'] == 1
    return data


def exercise(ui, service, rounds):
    ui.until("document.querySelectorAll('.rail-projects .directory-select').length===8")
    assert ui.js("typeof gc==='function' && typeof WeakRef==='function'"), "V8 test flags unavailable"
    ui.js("window.__fixtureRefs = {}; void 0")
    active = service.context()["agy"]
    with active.lock:
        active.state["messages"] = [dict(role="agent" if i%2 else "user", text=f"Row-{i:04d} " + "text "*200)
                                     for i in range(800)]
    pid = ui.view.page().renderProcessPid()
    rows = [sample(ui, service, pid, 0)]
    for iteration in range(1, rounds+1):
        track(ui, "hub", ".project-reading")
        for index in (1,0):
            label = f'Project{index}'
            ui.js("""Array.from(document.querySelectorAll('.rail-projects .directory-select'))
              .find(button=>button.querySelector('strong')?.textContent===%s).click()""" % json.dumps(label))
            ui.until("""!document.querySelector('.main-stack').inert &&
              document.querySelector('.hub-path')?.textContent.endsWith(%s)""" % json.dumps(label))
            ui.wait(120)
        ui.js("document.querySelector('[aria-controls=project-chat]').click()")
        ui.until("document.querySelector('.agy-transcript')?.textContent.includes('Row-0799')")
        track(ui,"transcript",".agy-transcript")
        ui.js("document.querySelector('[data-history=older]').click()")
        ui.until("document.querySelector('.agy-transcript')?.textContent.includes('Row-0775')")
        assert ui.js("document.querySelectorAll('.agy-transcript article').length") == 24
        track(ui,"article",".agy-transcript article")
        ui.js("document.querySelector('.project-chat-heading button').click()")
        ui.js("""document.querySelector('[data-workspace="3"]').click()""")
        ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
        ui.js("document.querySelector('[data-view-canvas]').click()")
        ui.until("!!document.querySelector('.react-flow__node-memory')")
        ui.wait(200)
        track(ui,"flow",".react-flow")
        track(ui,"node",".react-flow__node-memory")
        track(ui,"layers",".studio-layers")
        ui.js("""document.querySelector('[data-workspace="0"]').click()""")
        ui.until("!document.querySelector('.react-flow') && !!document.querySelector('.hub-path')")
        rows.append(sample(ui,service,pid,iteration))
    ui.wait(1800)
    tail = sample(ui,service,pid,'settled')
    assert len({r["used"] for r in rows}) > 2, "Heap reporting was quantized"
    print(json.dumps(dict(rounds=rounds, retained_growth_bytes=round(
        statistics.median(r['used'] for r in rows[-3:])-statistics.median(r['used'] for r in rows[1:4])),
        settled_detached=tail['detached'])), flush=True)
    assert not tail['old_articles'], "last detached transcript still contains message rows"
    assert all(tail['retained'][key]==0 for key in ('flow','node','layers','article','hub')), tail['retained']
    assert tail['retained']['transcript'] <= 1, "more than one previous chat shell retained"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("dist", type=Path)
    p.add_argument("--rounds", type=int, default=12)
    p.add_argument("--ui-root", type=Path)
    args = p.parse_args()
    assert 6 <= args.rounds <= 100
    dist = args.dist.resolve()
    assert (dist/"index.html").is_file()
    root = (args.ui_root or dist.parent).resolve()
    os.environ["QT_QPA_PLATFORM"]="offscreen"
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"]="--disable-gpu --enable-precise-memory-info --js-flags=--expose-gc"
    sys.path[:0]=[str(root/'tests'),str(root.parent/'协作核心')]
    import verify_project_navigation as ui
    from verify_idle_window import prepare
    app = ui.QApplication([])
    view = ui.view = ui.QWebEngineView()
    view.resize(1280,820)
    with tempfile.TemporaryDirectory(prefix="v6-heap-") as d, ExitStack() as stack:
        base=Path(d).resolve()
        project=base/'Project0'
        project.mkdir()
        stack.enter_context(patch("workspace_hub.import_desktop_projects",new=lambda *_:None))
        stack.enter_context(patch("project_setup.setup",new=lambda *_:{}))
        stack.enter_context(patch("v6_server.recover_stage_context",new=lambda *_:None))
        stack.enter_context(patch("workbench_health.preference",new=lambda:base/"disabled"))
        prepare(ui,base,project)
        handle = ui.ServerHandle(project,dist_dir=dist,hosts_override={},sessions_root=base/"sessions",
                                 desktop_chat=False).start()
        try:
            view.show()
            view.load(ui.QUrl(f"http://127.0.0.1:{handle.port}/?"+urlencode(dict(nonce=handle.auth_nonce))))
            exercise(ui, handle.app.state.service, args.rounds)
        finally:
            view.setUrl(ui.QUrl('about:blank'))
            ui.wait(180)
            view.close()
            handle.stop()
    print("PASS renderer heap instrumentation and offline navigation",flush=True)


if __name__=="__main__":
    main()
