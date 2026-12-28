"""Exercise project-scoped canvas writes and desktop navigation in Qt WebEngine."""
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.parse import urlencode

import verify_project_navigation as ui
from v6_store import V6Store


def click(label):
    button = f"[...document.querySelectorAll('button')].find(b=>b.textContent.trim()==='{label}' && b.offsetWidth && !b.disabled)"
    ui.until(f"!!({button})")
    ui.js(f"({button}).click()")


def revision_checks(root):
    ui.view.resize(1280, 780)
    store = V6Store(root, hosts_override={})
    def save(**fields):
        store.memory_mutate(dict(response="compact", **fields), authenticated=True)
        return store.memory._load_events()[-1]["entry_id"]
    old = save(action="propose", title="构建约定", text="初版指令", kind="decision")
    save(action="confirm", entry_id=old)
    ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
    ui.until("document.querySelector('.memory-stages [data-stage=active] span')?.textContent==='1'")
    ui.until("document.querySelector('.react-flow')?.clientHeight>200")
    click("列表")
    row = "document.querySelector('.memory-table tbody tr')"
    ui.until(row + "?.textContent.includes('构建约定')")
    ui.js(row + ".click()")
    click("起草新版本")
    ui.until("!!document.querySelector('.revision-source')")
    assert ui.js("document.querySelector('.context-drawer textarea').value==='初版指令'")
    assert ui.js("document.querySelector('.context-drawer input').readOnly")
    assert ui.js("[...document.querySelectorAll('button')].some(b=>b.textContent==='提交候选版本'&&b.disabled)")
    ui.js("""const input=document.querySelector('.context-drawer textarea');
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,'更新指令');
        input.dispatchEvent(new Event('input',{bubbles:true}))""")
    click("提交候选版本")
    ui.until(row+"?.textContent.includes('待确认')")
    assert store.memory_view(dict(view="list",stage="active"))["total"] == 1
    ui.js(row + ".click()")
    click("确认生效")
    ui.until("!!document.querySelector('.memory-versions summary')")
    ui.js("document.querySelector('.memory-versions summary').click()")
    click("用当前版本替代此条")
    click("确认替代")
    ui.until("document.querySelector('[data-stage=superseded] span')?.textContent==='1'")
    assert store.memory_view(dict(view="detail",id=old))["entry"]["stage"] == "superseded"
    assert store.memory_view(dict(view="list",stage="active"))["total"] == 1
    ui.js("document.querySelector('[data-stage=superseded]').click()")
    ui.until(row+"?.textContent.includes('已替代')")
    ui.js(row + ".click()")
    click("查看替代版本")
    ui.until("document.querySelector('.context-drawer textarea')?.value.includes('更新指令')")
    ui.view.resize(920, 670)
    ui.wait(180)
    assert ui.js("document.documentElement.scrollWidth<=innerWidth")
    print("PASS draft, pending, approval, explicit supersession, history, current revision")


def canvas_checks(a, b, entered, release, reject):
    def folders(root):
        layout = V6Store(root, hosts_override={}).get_value("canvas", {})
        return {n["id"] for n in layout.get("nodes", []) if n["id"].startswith("folder-")}

    def select(root, wait_for_layout=True):
        ui.js("Array.from(document.querySelectorAll('.directory-select')).find(b=>b.title===" +
              json.dumps(str(root)) + ").click()")
        ui.until("document.querySelector('.directory-select[aria-current=true]')?.title===" +
                 json.dumps(str(root)) + " && !document.querySelector('.main-stack').inert")
        ui.until("!!document.querySelector('.save-status')")
        if wait_for_layout:
            ui.until("!document.querySelector('.save-status').disabled")

    ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
    ui.until("!!document.querySelector('.save-status')")
    ui.until("!document.querySelector('.save-status').disabled")
    ui.js("window.addFolder=()=>[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
    ui.js("addFolder()")
    ui.wait(70)
    select(b)
    first = folders(a)
    assert len(first) == 1 and not folders(b), "debounced edit lost or saved to another project"
    release.clear()
    try:
        ui.js("addFolder()")
        ui.until("document.querySelector('.save-status').textContent.includes('正在保存')")
    finally:
        release.set()
    ui.until("document.querySelector('.save-status').textContent.includes('已同步')")
    second = folders(b)
    assert len(second) == 1 and first.isdisjoint(second)
    ui.js("""const originalFetch = window.fetch;
        window.fetch = async (...args) => {
            const response = await originalFetch(...args);
            if (String(args[0]).includes('/memory?')) {
                await new Promise(resolve => { window.releaseLayoutRead = resolve; });
            }
            return response;
        }""")
    select(a, wait_for_layout=False)
    ui.until("typeof window.releaseLayoutRead === 'function'")
    assert ui.js("document.querySelector('.save-status').disabled && [...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').disabled"), "layout writable during initial read"
    ui.js("window.fetch = originalFetch; releaseLayoutRead()")
    ui.until("!document.querySelector('.save-status').disabled")
    entered.clear()
    release.clear()
    try:
        ui.js("addFolder()")
        for _ in range(60):
            if entered.is_set():
                break
            ui.wait(40)
        assert entered.is_set()
        ui.js("addFolder()")
        ui.wait(800)
        ui.js("Array.from(document.querySelectorAll('.directory-select')).find(b=>b.title===" +
              json.dumps(str(b)) + ").click()")
        ui.wait(120)
    finally:
        release.set()
    ui.until("document.querySelector('.directory-select[aria-current=true]')?.title===" + json.dumps(str(b)))
    assert len(folders(a)) == 3 and first <= folders(a) and folders(b) == second
    # The project label updates before the new project's asynchronous layout read.
    # A click on the disabled button would skip the fault injection entirely.
    ui.until("!document.querySelector('.main-stack').inert && document.querySelector('.save-status')?.disabled === false")
    entered.clear()
    reject.set()
    ui.js("addFolder()")
    for _ in range(100):
        if entered.is_set():
            break
        ui.wait(40)
    assert entered.is_set(), "expected a canvas write to hit the injected failure"
    ui.js("Array.from(document.querySelectorAll('.directory-select')).find(b=>b.title===" +
          json.dumps(str(a)) + ").click()")
    ui.until("document.querySelector('.save-status')?.textContent.includes('保存失败') && !document.querySelector('.main-stack').inert")
    assert folders(b) == second
    assert ui.js("document.querySelector('.directory-select[aria-current=true]').title") == str(b)
    reject.clear()
    select(a)
    assert len(folders(b)) == 2 and second <= folders(b) and len(folders(a)) == 3



def leave_canvas(a, entered, release, reject):
    def tab(index):
        ui.js(f"document.querySelector('[data-workspace=\"{index}\"]').click()")

    def edit():
        ui.until("document.querySelector('.save-status')?.disabled === false")
        ui.js("[...document.querySelectorAll('button')].find(b=>b.textContent==='新建文件夹容器').click()")
        ui.wait(70)

    def saved():
        return len(V6Store(a, hosts_override={}).get_value("canvas", {}).get("nodes", []))

    tab(3)
    edit()
    tab(1)
    ui.until("!document.querySelector('.save-status')")
    count = saved()
    assert count > 0, "canvas edit lost on workspace navigation"
    tab(3)
    entered.clear()
    release.clear()
    try:
        edit()
        for _ in range(60):
            if entered.is_set():
                break
            ui.wait(30)
        assert entered.is_set()
        edit()
        tab(1)
        ui.wait(100)
    finally:
        release.set()
    ui.until("!document.querySelector('.save-status')")
    assert saved() == count + 2
    tab(3)
    reject.set()
    edit()
    tab(1)
    ui.until("document.querySelector('.save-status')?.textContent.includes('保存失败')")
    assert saved() == count + 2
    reject.clear()
    tab(1)
    ui.until("!document.querySelector('.save-status')")
    assert saved() == count + 3


def directory_overlay():
    ui.view.setZoomFactor(1.25)
    ui.js("document.querySelector('.directory-compact-toggle').click()")
    ui.until("!!document.querySelector('.directory-panel.compact-open')")
    ui.js("""const outside=document.elementFromPoint(innerWidth-12,innerHeight/2);
        outside.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}));outside.click()""")
    ui.until("!document.querySelector('.directory-panel.compact-open')")


def navigation_checks():
    for locale in ('zh-CN', 'en'):
        ui.js("document.documentElement.lang=" + json.dumps(locale) +
              ";window.dispatchEvent(new Event('workbench:appearance'))")
        ui.wait(120)
        for page in range(1, 6):
            ui.js("window.dispatchEvent(new KeyboardEvent('keydown',{key:" + json.dumps(str(page)) +
                  ",altKey:true,bubbles:true}))")
            ui.until(f"document.querySelector('[data-workspace=\"{page-1}\"]')?.getAttribute('aria-current')==='page'")
            assert ui.js(f"document.querySelector('[data-workspace=\"{page-1}\"]').title.endsWith('Alt+{page}')")
        assert ui.js("""[...document.querySelectorAll('[data-workspace],.rail-settings,.rail-health,.rail-search')].every(b=>{
            const r=b.getBoundingClientRect();
            return r.width>0 && r.left>=0 && r.right<=innerWidth && r.bottom<=innerHeight &&
                b.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
        })"""), locale
        assert ui.js("document.querySelector('[data-workspace=\"0\"]').title.includes('工作区')") == (locale == 'zh-CN')
    ui.js("document.querySelector('.workspace-tabs button:not([data-workspace])').click()")
    ui.js("window.dispatchEvent(new KeyboardEvent('keydown',{key:'3',altKey:true,bubbles:true}))")
    ui.until("document.querySelector('[data-workspace=\"2\"]').getAttribute('aria-current')==='page'")


if __name__ == '__main__':
    dist = Path(sys.argv[1]).resolve()
    app = ui.QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        a, b = [Path(directory)/name for name in ('Alpha', 'Beta')]
        a.mkdir()
        b.mkdir()
        ui.add_workspace_root(a, b)
        handle = ui.ServerHandle(a, dist_dir=dist, hosts_override={})
        service = handle.app.state.service
        dispatch = service.dispatch
        entered, release, reject = threading.Event(), threading.Event(), threading.Event()
        release.set()

        def delayed(method, path, query, data):
            if path == 'memory/canvas':
                entered.set()
                if reject.is_set():
                    raise ValueError("测试注入：画布写入失败")
                assert release.wait(8)
            return dispatch(method, path, query, data)

        service.dispatch = delayed
        view = ui.view = ui.QWebEngineView()
        view.resize(980, 680)
        view.show()
        handle.start()
        try:
            view.load(ui.QUrl(f"http://127.0.0.1:{handle.port}/?" + urlencode({"nonce":handle.auth_nonce})))
            ui.until("!!document.querySelector('.hub-path')")
            if 'revision' in sys.argv[2:]:
                revision_checks(a)
            elif 'leave' in sys.argv[2:]:
                leave_canvas(a, entered, release, reject)
            elif 'overlay' in sys.argv[2:]:
                directory_overlay()
            elif 'navigation' in sys.argv[2:]:
                navigation_checks()
            else:
                canvas_checks(a, b, entered, release, reject)
        finally:
            release.set()
            view.setUrl(ui.QUrl('about:blank'))
            ui.wait(120)
            view.close()
            handle.stop()
