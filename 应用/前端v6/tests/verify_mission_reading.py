"""Run with the desktop Python interpreter and a V6 dist directory as the argument."""
import functools
import json
import os
import queue
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
from PySide6.QtCore import QEventLoop, QTimer, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

project = {"name": "验收样例", "path": "example"}
output = "\n".join(f"line {n:03} | " + "逐行核对输出与验收记录。" * 8 for n in range(160))
runs = [
    {"run_id": f"R{n:02}", "title": f"任务 {n:02} | " + "需核验的长任务名称" * 5,
     "state": "running" if n == 1 else "submitted", "updated_at": "2026-12-07T08:00:00Z",
     "stages": [{"stage_id": "s1", "title": "核对", "state": "submitted",
                 "host": "fixture", "output": output, "expected_artifacts": []}]}
    for n in range(35)
]
bootstrap = {"project_epoch": 1, "active_project": project, "projects": [project], "hosts": {}, "runs": runs,
             "pool": {"entries": [], "workflow": {"enabled": False, "paid_allowed": False}}}

class Fixture(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = urlsplit(self.path).path
        if not path.startswith("/api/v6/"):
            return super().do_GET()
        route = path.removeprefix("/api/v6/")
        if route == "events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b": fixture\n\n")
            self.wfile.flush()
            while not closed.is_set():
                try:
                    message = chunks.get(timeout=0.1)
                except queue.Empty:
                    continue
                self.wfile.write(message)
                self.wfile.flush()
            return
        data = {"bootstrap": bootstrap, "runs": {"runs": runs},
                "workspace": {"project": "example", "document": {}, "sources": [], "inventory": [],
                              "runtime_paths": {}}}.get(route, {})
        if route == "files/tree":
            data = {"entries": []}
        if route == "agy/workdirs":
            data = {"workdirs": ["example"]}
        if route == "workspace":
            data["sources"] = [dict(id=i, name=i, path=i, mounted=True, exists=True) for i in ("A", "B")]
        if route in ("workspace/source-files", "workspace/source-read"):
            query = parse_qs(urlsplit(self.path).query)
            source = query["id"][0]
            filename = query.get("path", [""])[0]
            if source == "A" or filename == "slow.md":
                slow_started.set()
                release_slow.wait(5)
            data = ({"content": filename} if filename else
                    {"entries": [dict(path=name, size=1, archive=False) for name in (source + ".md", "slow.md")]})
        if route == "workspace/guide":
            guide = Path(__file__).resolve().parents[2] / "文档/工作台功能与目录.md"
            data = {"content": guide.read_text(encoding="utf-8")}
        if route == "workspace/cooperative-tasks":
            data = {"tasks": [{"id":"fixture-task", "title":"检查截图", "state":"review"}]}
        if route == "agy/state":
            data = dict(phase="ready",session="fixture-session",topic="project",models=[dict(id="fixture",name="fixture")],
                        model="fixture", messages=[], permissions=[], error="")
        if route.endswith("/benefit"):
            data = dict(tokens=16, calls=1, accepted=0, stages=1, samples=[], minimum=3,
                        by_model=[dict(host="workbuddy", model="fixture-model", calls=1, tokens=16)],
                        baseline=None, token_range=None, saving=None, completion_delta=None)
        if route == "workspace/resources/skills":
            data = {"shared": {}, "skills": [{"name": "fixture-skill", "source": ".agents", "scope": "项目", "path": "example/skills/fixture-skill/SKILL.md"}]}
        if route == "workspace/resources/calls":
            data = {"total": 1, "calls": [{"id":"call-ui","at":"2026-12-06","task":"ui","host":"codex","model":"fixture","observations":[]}]}
        if route.endswith("/diff"):
            data = {"files": [], "diff": "", "content": ""}
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass  # The UI cancels superseded reads.

def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()

def js(code):
    loop, answer = QEventLoop(), []
    def receive(value):
        answer.append(value)
        loop.quit()
    view.page().runJavaScript(code, 0, receive)
    loop.exec()
    return answer[0]

def resize(width):
    view.resize(width, 680)
    wait(160)

def press(key):
    QTest.keyClick(view.focusProxy(), key)
    wait(30)

def click(selector):
    js(f"document.querySelector({json.dumps(selector)}).click()")
    wait(70)

def lum(rgb):
    c = [n / 255 for n in rgb]
    values = [n / 12.92 if n <= .04045 else ((n + .055) / 1.055) ** 2.4 for n in c]
    return sum(a * b for a, b in zip(values, [.2126, .7152, .0722]))

def check():
    for _ in range(50):
        if js("document.body.innerText.includes('还没有项目文档')"):
            break
        wait(100)
    assert js("document.body.innerText.includes('还没有项目文档')")
    click("details.hub-document > summary")
    for _ in range(25):
        if js("[...document.querySelectorAll('details.hub-document pre')].some(pre=>pre.textContent.includes('benefits/'))"): break
        wait(80)
    assert js("[...document.querySelectorAll('details.hub-document pre')].some(pre=>pre.textContent.includes('benefits/'))")
    assert js("document.querySelectorAll('details.hub-document table').length >= 2")
    click("details.hub-document > summary")
    click(".mount-strip button")
    for slow, fast, verify in (
        (".source-list article:nth-child(1) .source-name", ".source-list article:nth-child(2) .source-name",
         "document.querySelector('.source-browser strong')?.textContent.startsWith('B') && document.querySelector('.source-files button')?.textContent.startsWith('B.md')"),
        (".source-files button:nth-child(2)", ".source-files button:nth-child(1)",
         "document.querySelector('.source-preview')?.textContent==='B.md'"),
    ):
        slow_started.clear()
        release_slow.clear()
        click(slow)
        assert slow_started.wait(2)
        click(fast)
        for _ in range(30):
            if js(verify):
                break
            wait(50)
        assert js(verify)
        release_slow.set()
        wait(200)
        assert js(verify)
    print("Out-of-order source and file responses preserved the latest selection", flush=True)
    js("[...document.querySelectorAll('.hub-sections button')].find(b => b.textContent === '项目资源').click()")
    wait(150)
    click("nav[aria-label='项目资源'] button:nth-child(1)")
    for _ in range(25):
        if js("document.body.innerText.includes('fixture-skill')"): break
        wait(80)
    assert js("document.body.innerText.includes('fixture-skill')")
    click("nav[aria-label='项目资源'] button:nth-child(3)")
    for _ in range(25):
        if js("document.body.innerText.includes('当前项目共 1 条调用记录')"): break
        wait(80)
    assert js("document.body.innerText.includes('当前项目共 1 条调用记录')")
    click(".workspace-tabs button:nth-child(2)")
    for _ in range(50):
        if js("document.querySelectorAll('.task-item').length===35"):
            break
        wait(100)
    assert js("document.querySelectorAll('.task-item').length===35")
    assert not js("!!document.querySelector('nav[aria-label=执行方式]')")
    click('button[data-workspace="0"]')
    click("nav[aria-label='项目资源'] button:nth-child(4)")
    for _ in range(50):
        if js("!!document.querySelector('[aria-label=查看协作任务收益] option[value=fixture-task]')"): break
        wait(80)
    assert js("!!document.querySelector('[aria-label=查看协作任务收益] option[value=fixture-task]')")
    js("const resource=document.querySelector('[aria-label=查看协作任务收益]');resource.value='fixture-task';resource.dispatchEvent(new Event('change',{bubbles:true}))")
    for _ in range(50):
        if js("[...document.querySelectorAll('button')].some(b=>b.textContent==='在此任务下对话')"): break
        wait(80)
    js("[...document.querySelectorAll('button')].find(b=>b.textContent==='在此任务下对话').click()")
    for _ in range(50):
        if js("document.querySelector('[aria-label=归属协作任务]')?.value==='fixture-task'"): break
        wait(80)
    assert js("document.querySelector('[aria-label=归属协作任务]').value==='fixture-task'")
    assert js("Array.from(document.querySelectorAll('#project-chat button')).some(b=>b.textContent==='切换对话') && document.querySelector('#project-chat form button').disabled")
    js("[...document.querySelectorAll('#project-chat button')].find(b=>b.textContent==='查看任务收益').click()")
    wait(100)
    assert js("!document.querySelector('#project-chat') && document.querySelector('[aria-label=查看协作任务收益]').value==='fixture-task'")
    click('button[aria-controls="project-chat"]')
    resize(1260)
    assert js("getComputedStyle(document.querySelector('#project-chat')).position!=='absolute'")
    resize(800)
    assert js("document.querySelector('.workspace-hub').inert && getComputedStyle(document.querySelector('#project-chat')).position==='absolute'")
    # Click an exposed backdrop pixel as a pointer user would.
    assert js('''(() => {
        const backdrop = document.querySelector('.chat-backdrop');
        const r = backdrop.getBoundingClientRect();
        const target = document.elementFromPoint(r.left + 2, r.top + r.height / 2);
        if (target !== backdrop) return false;
        target.click(); return true;
    })()'''), "chat backdrop is covered"
    wait(100)
    assert not js("document.querySelector('.workspace-hub').inert")
    resize(1001)
    click('button[data-workspace="1"]')
    click(".task-item:nth-child(18)")
    for _ in range(30):
        if js("document.querySelector('.execution-output pre')?.textContent.includes('line 075')"): break
        wait(80)
    assert js("document.querySelector('.review-pane').hidden")
    click("button[title=展开变更审查]")
    assert js("!document.querySelector('.review-pane').hidden")
    # A submitted task with no draft starts in reading mode.
    assert js("document.querySelector('.composer-body').hidden")
    click(".composer-fold")
    assert not js("document.querySelector('.composer-body').hidden")
    click(".composer-fold")
    assert js("document.querySelector('.composer-body').hidden")
    click(".composer-fold")
    assert js("!document.querySelector('.composer-body').hidden")
    assert js("document.body.innerText.includes('任务收益估算') && document.body.innerText.includes('16 Token')")
    js("[...document.querySelectorAll('summary')].find(n=>n.getClientRects().length && n.textContent.includes('任务收益估算')).click()")
    js("[...document.querySelectorAll('summary')].find(n=>n.getClientRects().length && n.textContent.includes('按执行端和型号')).click()")
    assert js("document.body.innerText.includes('workbuddy · fixture-model · 1 次调用 · 16 Token')")
    js("[...document.querySelectorAll('summary')].find(n=>n.getClientRects().length && n.textContent.includes('任务收益估算')).click()")
    js("""{ window.q=document.querySelector('.task-list'); window.o=document.querySelector('.execution-output');
    window.row=q.children[17]; window.line=document.createRange();
    let t=o.querySelector('pre').firstChild, i=t.textContent.indexOf('line 075');
    line.setStart(t,i);line.setEnd(t,i+8);
    window.snap=()=>{let t=o.querySelector('pre').firstChild, i=t.textContent.indexOf('line 075');
      line.setStart(t,i);line.setEnd(t,i+8);return JSON.stringify({row:Math.round(row.getBoundingClientRect().top-q.getBoundingClientRect().top),
      line:Math.round(line.getBoundingClientRect().top-o.getBoundingClientRect().top),queue:q.scrollTop,output:o.scrollTop})};
    q.scrollTop+=row.getBoundingClientRect().top-q.getBoundingClientRect().top-22;
    o.scrollTop+=line.getBoundingClientRect().top-o.getBoundingClientRect().top-22; }""")
    wait(150)
    assert js("o.querySelector('pre').textContent.split(String.fromCharCode(10)).length") == 160
    js("""window.draft=document.querySelector('textarea[aria-label="任务说明"]');
          draft.focus(); document.execCommand('insertText',false,'draft 75'); draft.setSelectionRange(2,6);""")
    def check_draft():
        assert js("document.activeElement===draft && draft.value==='draft 75' && draft.selectionStart===2 && draft.selectionEnd===6")
    def check_reading():
        offset = json.loads(js("snap()"))["line"]
        assert abs(offset - 22) <= 1, offset
        return offset
    def append_output(marker):
        payload = {"run_id":js("q.querySelector('.task-item.selected').dataset.runId"),"stage_id":"s1","stream":"stdout","text":"\n"+marker}
        chunks.put(("event: run_chunk\ndata: "+json.dumps(payload)+"\n\n").encode())
        for _ in range(50):
            if js("o.querySelector('pre').textContent.endsWith("+json.dumps(marker)+")"):
                return
            wait(50)
        raise AssertionError("fixture output was not rendered")
    offsets = [check_reading()]
    for turn in range(10):
        resize(980)
        offsets.append(check_reading())
        check_draft()
        if turn == 0:
            assert js("!!document.querySelector('.follow-button')")
            assert js("""(() => {
                const b = document.querySelector('.follow-button'), r = b.getBoundingClientRect();
                return b.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
            })()"""), "follow button is covered"
            held = js("o.scrollTop")
            append_output("paused output")
            assert js("o.scrollTop") == held
            check_reading()
        resize(1001)
        offsets.append(check_reading())
        check_draft()
        assert abs(json.loads(js("snap()"))["row"] - 22) <= 1
    print("line offsets", offsets, "draft and selection retained", flush=True)
    resize(980)
    click("button[data-pane=queue]")
    assert abs(json.loads(js("snap()"))["row"] - 22) <= 1
    assert js("o.clientHeight") == 0
    js("o.dispatchEvent(new Event('scroll'))")
    click("button[data-pane=execution]")
    check_reading()
    assert js("!!document.querySelector('.follow-button')")
    click("button[data-pane=queue]")
    js("document.querySelector('button[data-pane=queue]').focus()")
    visited=[]
    for _ in range(22):
        press(Qt.Key_Tab)
        assert js("!document.activeElement.closest('[hidden]')")
        label=js("document.activeElement.dataset.pane || document.activeElement.getAttribute('aria-label') || document.activeElement.textContent.trim()")
        visited.append(label)
        if label=="review":
            press(Qt.Key_Return)
        if label=="验收备注或退回原因":
            break
    print("Tab path",visited,flush=True)
    assert visited[-1]=="验收备注或退回原因"
    for theme in ["light","dark"]:
        js("document.documentElement.dataset.theme="+repr(theme));wait(220)
        ring,bg,w=json.loads(js("""JSON.stringify((()=>{
          const t=document.activeElement, c=document.createElement('canvas').getContext('2d');
          function rgb(){return [...c.getImageData(0,0,1,1).data].slice(0,3)}
          const a=[];for(let e=t.parentElement;e;e=e.parentElement)a.unshift(e);
          for(const e of a){c.fillStyle=getComputedStyle(e).backgroundColor;c.fillRect(0,0,1,1)}
          const b=rgb(),s=getComputedStyle(t);c.fillStyle=s.outlineColor;c.fillRect(0,0,1,1);
          return [rgb(),b,s.outlineWidth]})())"""))
        lo,hi=sorted((lum(ring),lum(bg))); ratio=(hi+.05)/(lo+.05)
        print(theme,"focus",ring,bg,w,round(ratio,2),flush=True)
        assert w=="2px" and ratio>=3
    for pane in ["queue","execution","queue"]:
        click(f"button[data-pane={pane}]")
        if pane=="queue":
            actual=js("getComputedStyle(q.querySelector('.status-running i')).animationName")
            reduced=js("matchMedia('(prefers-reduced-motion: reduce)').matches")
            assert actual==("none" if reduced else "mission-running")
            print("motion",reduced,actual,flush=True)
    click("button[data-pane=execution]")
    js("o.scrollTop-=190"); wait(50)
    held=js("o.scrollTop");wait(240)
    assert js("o.scrollTop") == held and js("!!document.querySelector('.follow-button')")
    print("manual hold",held,js("o.scrollTop"),flush=True)
    js("o.scrollTop=o.scrollHeight"); wait(110)
    append_output("following output")
    wait(80)
    for width in [980,1001,980,1001]:
        resize(width)
        distance=js("o.scrollHeight-o.clientHeight-o.scrollTop")
        print("following distance",width,distance,flush=True)
        assert abs(distance) < 1 and not js("!!document.querySelector('.follow-button')")

    view.setZoomFactor(1.25)
    resize(980)
    def hit_control(selector):
        assert js(f"""(() => {{
            const el=document.querySelector({json.dumps(selector)});
            el.scrollIntoView({{block:'nearest'}});
            const box=el.getBoundingClientRect();
            const hit=document.elementFromPoint(box.left+box.width/2,box.top+box.height/2);
            if (!el.contains(hit)) return false;
            hit.click(); return true;
        }})()"""), selector
        wait(100)
    hit_control('button[data-pane=review]')
    assert js("!document.querySelector('.review-pane').hidden")
    hit_control('button[data-pane=execution]')
    before = js("document.querySelector('.composer-body').hidden")
    hit_control('.composer-fold')
    assert js("document.querySelector('.composer-body').hidden") != before

if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    dist = Path(sys.argv[1]).resolve()
    assert (dist/"index.html").is_file()
    chunks = queue.Queue()
    closed = threading.Event()
    slow_started, release_slow = threading.Event(), threading.Event()
    server = ThreadingHTTPServer(("127.0.0.1",0), functools.partial(Fixture,directory=str(dist)))
    threading.Thread(target=server.serve_forever,daemon=True).start()
    app=QApplication([]); view=QWebEngineView(); view.resize(1001,680); view.show()
    view.load(QUrl(f"http://127.0.0.1:{server.server_port}/"))
    try:
        check()
    finally:
        closed.set(); server.shutdown(); server.server_close()
