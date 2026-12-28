"""Qt offline canvas benchmark. Only synthetic records and process counters."""
import sys, os, json, tempfile, time, threading
from pathlib import Path
from urllib.parse import urlencode
import verify_project_navigation as ui
from test_desktop_memory_view import MemoryViewTests
from v6_store import V6Store

def sample(tag,t=None):
    ui.wait(320)
    a=json.loads(ui.js("""JSON.stringify({
      dom:document.querySelectorAll('*').length,
      layers:document.querySelectorAll('.studio-layers [title]').length,
      flow:document.querySelectorAll('.react-flow').length,
      js:performance.getEntriesByType('resource').filter(x=>x.name.split('?')[0].endsWith('.js')).reduce((s,x)=>s+x.decodedBodySize,0)
      })"""))
    a.update(tag=tag,rendererPid=view.page().renderProcessPid(),hostPid=os.getpid(),heap=ui.js("performance.memory?.usedJSHeapSize || 0"))
    if t:a['ready_ms']=round((time.monotonic()-t)*1000)-320
    rows.append(a)
    if len(sys.argv)>2: Path(sys.argv[2]+".status").write_text(json.dumps(a),"utf8")
    print(json.dumps(a),flush=True)
    ui.wait(450)

def click(name):
    ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==="+json.dumps(name)+"&&b.offsetWidth&&!b.disabled).click()")
def tab(i):
    ui.js(f"document.querySelector('[data-workspace=\"{i}\"]').click()")
def run(root,dist):
    fixture=MemoryViewTests()
    fixture.store=V6Store(root,hosts_override={})
    fixture.seed(1200)
    first,second=fixture.view('auto')['entries'][:2]
    edge=dict(id="sample",source=first["id"],target=second["id"])
    fixture.store.set_value("canvas",dict(version=1,nodes=[],edges=[edge]))
    handle=ui.ServerHandle(root,dist_dir=dist,hosts_override={})
    service=handle.app.state.service
    original=service.dispatch
    writes=[]
    releases=threading.Event()
    def dispatch(method,path,q,d):
        if path=='memory/canvas':
            writes.append(len(d["layout"]["nodes"]))
            releases.wait(12)
        return original(method,path,q,d)
    service.dispatch=dispatch
    handle.start()
    try:
        t=time.monotonic()
        view.load(ui.QUrl(f"http://127.0.0.1:{handle.port}/?"+urlencode(dict(nonce=handle.auth_nonce))))
        ui.until("!!document.querySelector('.hub-path')")
        sample('home',t)
        t=time.monotonic()
        tab(3)
        ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
        sample('list',t)
        for i in range(2):
            t=time.monotonic()
            click("画布")
            ui.until("!!document.querySelector('.react-flow__node-memory')")
            sample('canvas'+str(i),t)
            assert rows[-1]['layers'] < 100 and rows[-1]['flow']==1
            ui.until("document.querySelector('.react-flow__edge-path')?.getTotalLength()>0")
            if i==0:
                for _ in range(8):
                    click("新建文件夹容器")
                    ui.wait(75)
                releases.set()
                ui.until("document.querySelector('.save-status')?.textContent.includes('已同步')")
                assert writes and writes[-1]==1210,writes
                print('writes',writes,flush=True)
                click("上下文")
                ui.until("!!document.querySelector('.context-reader')")
                sample('context')
                click("私有笔记")
                ui.wait(250)
                sample('private')
            click("列表")
            ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
            sample("return"+str(i))
        assert len(writes)<=2, writes
        assert all(not x['flow'] for x in rows if not x['tag'].startswith('canvas'))
        click("画布")
        ui.until("!!document.querySelector('.studio-layers [title]')")
        ui.js("document.querySelector('.studio-layers').scrollTop=1000000")
        ui.until("!!document.querySelector('.studio-layers [data-index=\"1209\"]')")
        ui.js("document.querySelector('.studio-layers [data-index=\"1209\"] button[title]').click()")
        ui.until("!!document.querySelector('.context-drawer textarea')")
        click("列表")
        ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
        assert ui.js("!document.querySelector('.react-flow')")
        tab(0)
        ui.until("!document.querySelector('.memory-workspace')")
        sample("left")
        saved=fixture.store.get_value("canvas",{})
        assert len(saved["nodes"])==1210
        assert saved['edges']==[edge] and all('handles' not in n for n in saved['nodes'])
        result=dict(rows=rows,writes=writes)
        if len(sys.argv)>2: (Path(sys.argv[2]+'.json')).write_text(json.dumps(result,indent=2),'utf8')
    finally:
        releases.set()
        view.setUrl(ui.QUrl('about:blank'))
        ui.wait(150)
        view.close()
        handle.stop()

rows=[]
app=ui.QApplication([])
view=ui.view=ui.QWebEngineView()
view.resize(1440,900)
view.show()
with tempfile.TemporaryDirectory(prefix="v6-bench-") as d:
    run(Path(d).resolve(),Path(sys.argv[1]).resolve())
