"""Isolated V6 cold start, visible idle, tray idle and optional timed soak on the installed build."""
from contextlib import ExitStack
import argparse
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import time
from unittest.mock import patch


def record(**data):
    print(json.dumps(data, ensure_ascii=True), flush=True)


def prepare(ui,base,project):
    def timed(wait_ms, code=None):
        loop, timer, result = ui.QEventLoop(), ui.QTimer(), []
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        def done(value):
            result.append(value)
            loop.quit()
        if code is not None:
            ui.view.page().runJavaScript(code, 0, done)
        timer.start(wait_ms)
        loop.exec()
        timer.stop()
        timer.timeout.disconnect()
        if code is not None:
            assert result
            return result[0]

    ui.wait=timed
    ui.js=lambda code:timed(3500,code)


    from test_desktop_memory_view import MemoryViewTests
    from v6_store import V6Store
    for i in range(1,8):
        path=base/f"Project{i}"
        path.mkdir()
        ui.add_workspace_root(project,path)
    fixture=MemoryViewTests()
    fixture.store=V6Store(project,hosts_override={})
    fixture.seed(1200)


def check_lazy(window,ui):
    assert not window.usage_tray._panel_ready and not window.connection_settings._controls_ready
    window.reading_size.set_language("en")
    ui.until("document.documentElement.lang==='en' && !document.querySelector('.workspace-tabs').textContent.includes('本机运行') && !document.querySelector('[aria-label=\"本机运行\"]')")
    ui.until("performance.getEntriesByType('resource').some(r=>decodeURIComponent(r.name).includes('界面英文-'))")
    window.reading_size.set_language("zh-CN")
    ui.until("!!document.querySelector('[aria-label=\"本机运行\"]')")
    ui.js("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='记录来源' && b.offsetWidth).click()")
    ui.until("!!document.querySelector('.record-inventory:not([hidden])')")
    ui.js("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='项目文档' && b.offsetWidth).click()")
    ui.until("!!document.querySelector('.hub-path')")
    window.usage_tray.open_panel()
    ui.wait(300)
    assert window.usage_tray._panel_ready and window.usage_tray.isVisible()
    window.usage_tray.restore()
    window.connection_settings.show_errors()
    ui.wait(300)
    assert window.connection_settings._controls_ready and window.connection_settings.dialog.isVisible()
    window.connection_settings.dialog.close()
    window.usage_tray.restore()
    ui.wait(300)
    record(lazy_controls=True,locale_roundtrip=True)


def soak(window,ui,base,project,began,seconds,wait_to,sample):
    """Alternate activity and idle windows while checking every cache boundary."""
    svc=window.server.app.state.service
    active=svc.context()["agy"]
    with active.lock:
        active.state["messages"]=[dict(role="agent" if i%2 else "user",text=f"Row-{i:04d} "+"text "*200) for i in range(800)]
    loops=0
    switches=0
    sleeps=0
    pid=window.page.renderProcessPid()
    start=time.monotonic()
    deadline=start+seconds
    ui.until("document.querySelectorAll('.rail-projects .directory-select').length===8")
    while time.monotonic()<deadline:
        cycle=time.monotonic()
        for index in (1,2,3,4,5,6,7,0):
            label=f"Project{index}"
            ui.js("""Array.from(document.querySelectorAll('.rail-projects .directory-select'))
                .find(button=>button.querySelector('strong')?.textContent===%s).click()""" % json.dumps(label))
            ui.until("""!document.querySelector('.main-stack').inert &&
                document.querySelector('.hub-path')?.textContent.endsWith(%s)""" % json.dumps(label))
            assert svc.active_project == base/label
            store=svc.context()["store"]
            if not loops:
                store.set_value("fixture_isolation",index)
            assert store.get_value("fixture_isolation")==index
            del store
            switches+=1
            ui.wait(260)
        ui.js("""document.querySelector('[aria-controls=project-chat]').click()""")
        ui.until("document.querySelector('.agy-transcript')?.textContent.includes('Row-0799')")
        assert ui.js("document.querySelectorAll('.agy-transcript article').length") == 24
        if not loops:
            ui.js("""{const box=document.querySelector('#project-chat textarea');
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(box,'fixture text');
            box.dispatchEvent(new Event('input',{bubbles:true}));}""")
            ui.wait(120)
        ui.until("document.querySelector('#project-chat textarea').value==='fixture text'")
        ui.js("document.querySelector('[data-history=older]').click()")
        ui.until("document.querySelector('.agy-transcript')?.textContent.includes('Row-0775')")
        ui.js("document.querySelector('[data-history=latest]').click()")
        ui.until("document.querySelector('.agy-transcript')?.textContent.includes('Row-0799')")
        ui.js("document.querySelector('.project-chat-heading button').click()")
        ui.js("""document.querySelector('[data-workspace="3"]').click()""")
        ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
        ui.js("""Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='画布'&&b.offsetWidth&&!b.disabled).click()""")
        ui.until("!!document.querySelector('.react-flow__node-memory')")
        ui.wait(450)
        assert 0 < ui.js("document.querySelectorAll('.studio-layers [title]').length") < 100
        ui.js("""document.querySelector('[data-workspace="0"]').click()""")
        ui.until("!document.querySelector('.react-flow') && !!document.querySelector('.hub-path')")
        ui.wait(500)
        loops+=1
        assert window.page.renderProcessPid()==pid
        if loops%10==0 and deadline-time.monotonic()>99:
            window.hide()
            ui.wait(90000)
            assert not window.page.isVisible()
            sample("hidden")
            window.usage_tray.restore()
            ui.until("!!document.querySelector('.hub-path')")
            ui.wait(1200)
            sleeps+=1
        elif seconds>=60:
            wait_to(min(cycle+60,deadline)-began)
        sample("cycle")
        assert window.page.isVisible()
        assert len(svc.context()["bus"].clients)==1
        record(loops=loops,switches=switches,sleeps=sleeps,run_seconds=round(time.monotonic()-start,2))
    svc.dispatch("POST","machine/reclaim",{}, {})
    assert len(svc.projects)==1
    sample("reclaimed")
    ui.wait(90000 if seconds>=90 else 500)
    sample("final_idle")
    record(stable=True,loops=loops,switches=switches,sleeps=sleeps,seconds=round(time.monotonic()-start,2))



def exercise(window, ui, args, base, project):
    from workbench_resources import ResourceMonitor
    from PySide6.QtGui import QPixmapCache
    ui.view=window.view
    svc=window.server.app.state.service
    ui.until("!!document.querySelector('.hub-path')")
    pid=window.page.renderProcessPid()
    assert pid > 0
    began=time.monotonic()
    def wait_to(t):
        while (left:=t-(time.monotonic()-began))>0:
            ui.wait(max(1,min(int(left*1000),10000)))
    def sample(tag):
        assert pid==window.page.renderProcessPid(), "Renderer restarted"
        assert window.server.thread.is_alive(), "Server stopped"
        snap=ResourceMonitor(renderer_pids=[pid]).snapshot()
        for _ in range(2):
            if not snap["partial"]:
                break
            ui.wait(150)
            snap=ResourceMonitor(renderer_pids=[pid]).snapshot()
        g=snap["groups"]
        with svc.lock:
            subscribers=sum(len(ctx["bus"].clients) for ctx in svc.projects.values())
        status=svc.cache_status()
        assert g["renderer"]["count"]==1 and not snap["partial"],"Incomplete process sample"
        info=dict(tag=tag,elapsed=round(time.monotonic()-began,2),host=g["host"]["private_mb"],
            renderer=g["renderer"]["private_mb"],private=snap["private_mb"],working=snap["tree_mb"],
            processes=snap["process_count"],threads=threading.active_count(),profile=snap["profile"],
            visible=window.page.isVisible(),cache=QPixmapCache.cacheLimit(),modules=len(sys.modules),
            subscribers=subscribers,cached=status["cached"],reclaimed=status["reclaimed_total"])
        if window.page.isVisible():
            info.update(dom=ui.js("document.querySelectorAll('*').length"),
                        js=ui.js("performance.getEntriesByType('resource').filter(x=>x.name.split('?')[0].endsWith('.js')).reduce((s,x)=>s+x.decodedBodySize,0)"))
        record(**info)
        assert subscribers<=2 and status["cached"]<=6, "Unbounded subscriptions or projects"
        assert snap["private_mb"] < 850, "Fixture exceeded memory safety ceiling"
    if args.smoke:
        ui.wait(1500)
        sample("quick")
        check_lazy(window,ui)
        if args.seconds:
            soak(window,ui,base,project,began,args.seconds,wait_to,sample)
        return
    for t in (2,10,30,60):
        wait_to(t)
        sample("home"+str(t))
    window.hide()
    for t in (100,150):
        wait_to(t)
        assert not window.page.isVisible()
        sample("tray"+str(t-60))
    window.usage_tray.restore()
    ui.until("!!document.querySelector('.hub-path')")
    wait_to(155)
    assert window.page.isVisible()
    sample("restored")
    if args.seconds:
        soak(window,ui,base,project,began,args.seconds,wait_to,sample)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("dist",type=Path)
    parser.add_argument('--smoke',action='store_true')
    parser.add_argument("--seconds",type=int,default=0)
    parser.add_argument('--standby',action='store_true')
    parser.add_argument('--real-delay',action='store_true')
    parser.add_argument("--software-test",action="store_true")
    args=parser.parse_args()
    dist=args.dist.resolve()
    assert (dist/"index.html").is_file()
    ui_root=dist.parent
    desktop=ui_root.parent/"桌面程序"
    os.environ["QT_QPA_PLATFORM"]="offscreen"
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"]="--disable-gpu" if args.software_test else ""
    sys.path[:0]=[str(ui_root/"tests"),str(desktop),str(ui_root.parent/"协作核心")]
    import first_use
    entry=runpy.run_path(str(desktop/"main.py"))["main"]
    import verify_project_navigation as ui
    import v6_window
    from PySide6.QtCore import QSettings
    from usage_tray import UsageTray
    app=ui.QApplication([])
    app.setStyleSheet(entry.__globals__["get_theme_qss"]("light"))
    with tempfile.TemporaryDirectory(prefix="v6-standby-") as directory, ExitStack() as stack:
        base=Path(directory).resolve()
        project=base/"Project0"
        project.mkdir()
        prefs=QSettings(str(base/"isolated.ini"),QSettings.Format.IniFormat)
        for module in ("display_preferences","connection_settings"):
            stack.enter_context(patch(module+".QSettings",return_value=prefs))
        stack.enter_context(patch("workbench_health.preference",new=lambda:base/"disabled"))
        stack.enter_context(patch("workspace_hub.import_desktop_projects",new=lambda *_:None))
        stack.enter_context(patch("project_setup.setup",new=lambda *_:{}))
        stack.enter_context(patch("v6_server.recover_stage_context",new=lambda *_:None))
        stack.enter_context(patch.object(UsageTray,"refresh",new=lambda *_:None))
        stack.enter_context(patch.object(v6_window.WorkbenchV6Window,"_connect_projects",new=lambda *_:None))
        stack.enter_context(patch.object(v6_window,"ServerHandle",new=lambda path,**kw:
            ui.ServerHandle(path,dist_dir=dist,hosts_override={},sessions_root=base/"sessions",
                            **(kw|{"desktop_chat":False}))))
        if args.seconds or args.standby:
            prepare(ui,base,project)
        window=v6_window.WorkbenchV6Window(project)
        window.resize(1280,820)
        window.show()
        try:
            if args.standby:
                from verify_renderer_standby import verify
                verify(window,ui,args.real_delay)
            else:
                exercise(window,ui,args,base,project)
        finally:
            window.close()
            deadline=time.monotonic()+18
            while window.server.thread.is_alive() and time.monotonic()<deadline:
                ui.wait(100)
            window.server.stop()
            assert not window.server.thread.is_alive(), "Server cleanup failed"
    record(done=True)
