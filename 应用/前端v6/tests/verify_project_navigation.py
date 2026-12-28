"""Qt WebEngine navigation regression against the real loopback API and three temporary projects."""
import os
import json
import sqlite3
from contextlib import closing
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

core = Path(__file__).resolve().parents[2] / "协作核心"
sys.path.insert(0, str(core))
from v6_server import ServerHandle
from worktree_runner import add_workspace_root


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def js(code):
    loop, output = QEventLoop(), []
    def done(value):
        output.append(value)
        loop.quit()
    view.page().runJavaScript(code, 0, done)
    QTimer.singleShot(2500, loop.quit)
    loop.exec()
    assert output, "Qt renderer timed out"
    return output[0]


def until(code):
    for _ in range(100):
        if js(code):
            return
        wait(80)
    raise AssertionError(code)


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    assert (dist / "index.html").is_file()
    with tempfile.TemporaryDirectory(prefix="workbench-nav-") as directory:
        roots = [Path(directory) / 'Alpha', Path(directory) / 'Beta']
        roots.append(roots[1] / 'Gamma')
        for root in roots:
            root.mkdir()
        add_workspace_root(roots[0], roots[1])
        desktop = roots[0] / "desktop"
        desktop.mkdir()
        catalog = [dict(name=p.name, path=str(p)) for p in [roots[1], roots[2], roots[2], roots[0] / "gone"]]
        (desktop / "workspace.json").write_text(json.dumps(dict(projects=catalog)), encoding="utf-8")
        (desktop / "memory.json").write_text(json.dumps(dict(spaces=[dict(name="notes", entries=[
            dict(title="Archive note", text="Memory proof")])])), encoding="utf-8")
        archive = roots[0] / "历史记录" / "sample"
        database = archive / "来源/.workbench-connector/exchange.sqlite3"
        database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("CREATE TABLE tasks(id,state,body,result,review)")
            db.execute("INSERT INTO tasks VALUES(?,?,?,?,?)", ("archived-id","submitted","{}","{}",json.dumps("Review proof")))
        (roots[0] / ".workbench/migration-receipt.json").write_text(json.dumps([dict(archive=str(archive))]), encoding="utf-8")
        handle = ServerHandle(roots[0], dist_dir=dist, hosts_override={}, pick_directory=lambda: None)
        service = handle.app.state.service
        original = service.dispatch
        routes = []
        cli_projects = []
        opened_directories = []
        faults = set()
        def dispatch(method, path, query, data):
            routes.append(path)
            if path == "projects/open" and method == "POST":
                opened_directories.append(data["path"])
                return {"path": data["path"]}
            if path == "gemini/open" and method == "POST":
                cli_projects.append(data["project"])
                return {"project": data["project"], "pid": 123}
            if path in ("projects/select", "bootstrap"):
                time.sleep(0.16)
            if path in faults:
                faults.remove(path)
                raise ValueError("验收失败样例")
            return original(method, path, query, data)
        service.dispatch = dispatch
        app = QApplication([])
        view = QWebEngineView()
        view.resize(1100, 760)
        view.show()
        handle.start()
        view.load(QUrl(f"http://127.0.0.1:{handle.port}/?" + urlencode({"nonce":handle.auth_nonce})))
        try:
            until("document.querySelectorAll('.rail-projects .directory-select').length===3 && !!document.querySelector('.hub-path')")
            wait(250)
            assert routes.count("bootstrap")==1
            from unittest.mock import patch
            other_chat = service.context(roots[1])["agy"]
            other_chat.session = "fixture-native"
            with other_chat.lock:
                other_chat.state["permissions"] = [dict(id=5, title="Read fixture", detail="git status --short",
                    options=[dict(id="one", name="Allow", kind="allow_once")])]
            until("!!document.querySelector('.permission-notice button')")
            js("document.querySelector('.permission-notice button').click()")
            until("document.querySelector('.pending-list')?.textContent.includes('git status --short')")
            assert js("document.querySelector('.pending-list').textContent.includes('Beta')")
            with patch.object(other_chat, "send") as send:
                js("document.querySelector('.pending-list button').click()")
                until("!document.querySelector('.permission-notice')")
                assert send.call_args.kwargs["result"]["outcome"]["optionId"] == "one"
            assert service.active_project == roots[0] and not other_chat.state["permissions"]
            with patch.object(other_chat, "send") as send, patch("antigravity_acp.check_personal_route"):
                other_chat.state.update(phase="ready",model="fixture",models=[dict(id="fixture")])
                other_chat.action("prompt",dict(session="fixture-native",model="fixture",text="demo"))
                def ask(n):
                    with other_chat.lock:
                        other_chat.incoming(dict(method="session/request_permission",id=n,params=dict(
                            sessionId="fixture-native",toolCall=dict(kind="execute",toolCallId=str(n),title="Step "+str(n)),
                            options=[dict(optionId="allow",name="Allow",kind="allow_once")])))
                ask(1)
                until("!!document.querySelector('.permission-notice button')")
                js("if (!document.querySelector('.pending-list')) document.querySelector('.permission-notice button').click()")
                until("document.querySelector('.pending-list .primary')?.textContent.includes('本任务都允许')")
                js("document.querySelector('.pending-list .primary').click()")
                until("document.querySelector('.pending-list')?.textContent.includes('撤回本任务授权')")
                ask(2)
                assert not other_chat.state["permissions"]
                assert send.call_args.kwargs["id"] == 2
                with other_chat.lock:
                    other_chat.update(dict(sessionUpdate="tool_call_update",toolCallId="2",status="completed"))
                until("document.querySelector('.pending-list [data-step=completed]')?.textContent.includes('Step 2')")
                assert js("document.querySelector('.pending-list').textContent.includes('自动允许')")
                js("Array.from(document.querySelectorAll('.pending-list button')).find(b=>b.textContent.includes('撤回本任务授权')).click()")
                until("!document.querySelector('.pending-list').textContent.includes('撤回本任务授权')")
                ask(3)
                until("!!document.querySelector('.pending-list .primary')")
                assert len(other_chat.state["permissions"]) == 1
                with other_chat.lock:
                    other_chat.finished(dict(stopReason="cancelled"))
                until("document.querySelector('.permission-notice')?.textContent.includes('已取消')")
                js("document.querySelector('.permission-notice button:last-child').click()")
                until("!document.querySelector('.permission-notice')")
                assert service.active_project == roots[0]
                print("Cross-project turn grant, automatic reply, live steps, revoke and close passed.",flush=True)
            js("""window.buttons=Array.from(document.querySelectorAll('.rail-projects .directory-select'));
                window.hub=document.querySelector('.workspace-hub');window.empty=0;
                new MutationObserver(()=>{if(!document.querySelector('.rail-projects button'))empty++})
                  .observe(document.querySelector('.rail-projects'),{childList:true});
                window.nameNow=()=>document.querySelector('.rail-projects .selected strong').textContent;
                buttons[0].click()""")
            wait(80)
            assert routes.count("projects/select")==0 and js("hub===document.querySelector('.workspace-hub')")
            js("document.querySelector('.project-cli').click()")
            until("document.querySelector('.toast-stack').textContent.includes('Gemini CLI')")
            assert cli_projects == [str(roots[0])]
            js("document.querySelector('[aria-controls=project-chat]').click()")
            until("!!document.querySelector('#project-chat textarea')")
            js("const draft=document.querySelector('#project-chat textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(draft,'Alpha draft');draft.dispatchEvent(new Event('input',{bubbles:true}))")
            js("buttons[1].click()")
            until("document.querySelector('.main-stack').inert")
            assert js("buttons.every(b=>b.isConnected && getComputedStyle(b).opacity==='1')")
            js("for(let n=0;n<19;n++)buttons[n===18?2:n%3].click()")
            until("!document.querySelector('.main-stack').inert && nameNow()==='Gamma'")
            until("document.querySelector('.hub-path').textContent.endsWith('Gamma')")
            assert js("!document.querySelector('#project-chat')")
            js("window.dispatchEvent(new KeyboardEvent('keydown',{ctrlKey:true,key:'k'}))")
            until("!!document.querySelector('.command-list')")
            js("Array.from(document.querySelectorAll('.command-list button')).find(b=>b.textContent.includes('打开 Gemini CLI')).click()")
            until("document.querySelectorAll('.toast').length>0")
            wait(150)
            assert cli_projects == [str(roots[0]), str(roots[2])]
            js("document.querySelector('[aria-controls=project-chat]').click()")
            until("!!document.querySelector('#project-chat textarea')")
            assert js("document.querySelector('#project-chat textarea').value===''")
            js("document.querySelector('.project-chat-heading button').click()")
            assert service.active_project == roots[2] and routes.count('projects/select') <= 2
            assert js("empty===0 && buttons.every(b=>b.isConnected)")
            print("20 clicks, final Gamma, select posts",routes.count('projects/select'), "empty list 0",flush=True)
            js("window.hub=document.querySelector('.workspace-hub');document.querySelector('[aria-label=挂载工作目录]').click()")
            until("!!document.querySelector('.rail-add .full')")
            js("document.querySelector('.rail-add .full').click()")
            until("document.querySelector('.main-stack').inert")
            until("!document.querySelector('.main-stack').inert")
            assert js("hub===document.querySelector('.workspace-hub') && nameNow()==='Gamma'")
            faults.add("projects/select")
            js("buttons[0].click()")
            until("document.querySelector('.main-stack').inert")
            until("!document.querySelector('.main-stack').inert")
            assert service.active_project == roots[2] and js("nameNow()==='Gamma' && hub===document.querySelector('.workspace-hub')")
            faults.add("bootstrap")
            js("buttons[1].click()")
            until("!!document.querySelector('.connection-banner') && !document.querySelector('.main-stack').inert")
            assert service.active_project == roots[1] and js("!document.querySelector('.workspace-hub') && !document.querySelector('.rail-projects .selected')")
            js("document.querySelector('.connection-banner button').click()")
            until("!document.querySelector('.main-stack').inert && nameNow()==='Beta'")
            until("document.querySelector('.hub-path').textContent.endsWith('Beta')")
            assert js("buttons.every(b=>b.isConnected) && empty===0")
            print("cancel and select failure kept view; bootstrap failure removed stale controls; retry selected Beta",flush=True)

            # Keyboard navigation from the project-only picker must preserve the global palette.
            def project_picker():
                js("""{
                    const trigger = document.querySelector('.project-switch');
                    trigger.focus();
                    trigger.click();
                }""")
                until("document.activeElement.matches('[role=dialog] input[data-autofocus]')")
                assert js("""Array.from(document.querySelectorAll('.command-list button'), b => b.title)
                    .sort().join('|') === buttons.filter(b => !b.disabled).map(b => b.title).sort().join('|')""")

            def popup_key(key):
                js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',"
                   "{bubbles:true, cancelable:true, key:" + json.dumps(key) + "}))")

            def choose_project(query, target):
                project_picker()
                js("""{
                    const input = document.activeElement;
                    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input, %s);
                    input.dispatchEvent(new Event('input', {bubbles:true}));
                }""" % json.dumps(query))
                expected = json.dumps(str(target))
                until("document.querySelectorAll('.command-list button').length===1 && "
                      "document.querySelector('.command-list button.selected')?.title===" + expected)
                popup_key("Enter")
                until("!document.querySelector('.command-list') && !document.querySelector('.main-stack').inert && "
                      "document.querySelector('.project-switch')?.title===" + expected)
                assert service.active_project == target

            project_picker()
            popup_key("Escape")
            until("!document.querySelector('.command-list') && document.activeElement.matches('.project-switch')")
            assert service.active_project == roots[1]
            choose_project("gAmMa", roots[2])
            choose_project(str(roots[0]), roots[0])
            js("window.dispatchEvent(new KeyboardEvent('keydown',{ctrlKey:true,key:'k'}))")
            until("document.activeElement.matches('[role=dialog] input[data-autofocus]')")
            assert js("document.querySelector('.command-list').textContent.includes('打开 Gemini CLI')")
            popup_key("Escape")
            until("!document.querySelector('.command-list')")
            print("Project picker name/path filtering, focus return and global Ctrl+K passed.", flush=True)
            js("buttons[0].click()")
            until("nameNow()==='Alpha' && !document.querySelector('.main-stack').inert")
            assert not js("document.body.innerText.includes('旧版工作区入口') || !!document.querySelector('.legacy-projects')")
            assert [r["path"] for r in service.roots()] == list(map(str, roots))
            assert "workspace/legacy-tasks" not in routes and "workspace/legacy-memory" not in routes
            js("document.querySelector('.workspace-tabs button:nth-child(2)').click()")
            until("!!document.querySelector('.task-pane .project-archive summary')")
            js("document.querySelector('.task-pane .project-archive summary').click()")
            until("document.querySelector('.task-pane .project-archive pre')?.textContent.includes('Review proof')")
            js("document.querySelector('.workspace-tabs button[aria-label=项目记忆]').click()")
            until("!!document.querySelector('button[title=上下文档案与规则]')")
            js("document.querySelector('button[title=上下文档案与规则]').click()")
            until("!!document.querySelector('.studio .project-archive summary')")
            js("document.querySelector('.studio .project-archive summary').click()")
            until("document.querySelector('.studio .project-archive pre')?.textContent==='Memory proof'")
            print("One project list; missing and duplicate paths skipped; task and memory archives accessible", flush=True)
            js("document.querySelector('button[aria-label=模型用量与网关]').click()")
            until("!!document.querySelector('nav[aria-label=全局模型用量与网关]')")
            js("[...document.querySelectorAll('nav[aria-label=全局模型用量与网关] button')].find(b=>b.textContent==='网关与代理').click()")
            until("!!document.querySelector('.gateway-settings select')")
            js("window.gatewayPanel=document.querySelector('.gateway-settings'); buttons[1].click()")
            until("!document.querySelector('.main-stack').inert && buttons[1].getAttribute('aria-current')==='true'")
            assert js("gatewayPanel===document.querySelector('.gateway-settings') && !document.querySelector('.hub-path')")
            print("Global gateway tab survived project switch.", flush=True)
            view.resize(680, 760)
            until("document.querySelector('.directory-compact-toggle').offsetWidth>0")
            js("document.querySelector('.directory-compact-toggle').click()")
            until("document.querySelector('.rail-projects').offsetWidth>0")
            until("document.activeElement.matches('.directory-panel .directory-select[aria-current=true]')")
            popup_key("Escape")
            until("document.activeElement.matches('.directory-compact-toggle[aria-expanded=false]') && "
                  "!document.querySelector('.rail-projects').offsetWidth")
            js("document.querySelector('.directory-compact-toggle').click()")
            until("document.querySelector('.rail-projects').offsetWidth>0")
            js("document.querySelector('[aria-label=\"打开文件夹 Gamma\"]').click()")
            until("document.querySelector('.toast-stack').textContent.includes('已在资源管理器中打开')")
            assert opened_directories == [str(roots[2])] and service.active_project == roots[1]
            view.resize(1100, 760)
            assert js("buttons[2].closest('ul').parentElement.querySelector('.directory-select')===buttons[1]")
            js("document.querySelector('[aria-label=\"折叠 Beta\"]').click()")
            until("document.querySelectorAll('.directory-select').length===2")
            js("document.querySelector('[aria-label=\"展开 Beta\"]').click()")
            until("document.querySelectorAll('.directory-select').length===3")
            js("document.querySelector('[aria-label=\"移除目录 Beta\"]').click()")
            assert js("document.querySelector('.directory-actions p').textContent.includes('1 个已登记子目录')")
            js("Array.from(document.querySelectorAll('.directory-actions button')).find(b=>b.textContent==='取消').click()")
            assert service.active_project == roots[1] and len(service.roots()) == 3
            js("document.querySelector('[aria-label=\"移除目录 Beta\"]').click()")
            js("Array.from(document.querySelectorAll('.directory-actions button')).find(b=>b.textContent==='确认移除').click()")
            until("nameNow()==='Alpha' && document.querySelectorAll('.directory-select').length===2")
            assert roots[1].is_dir() and roots[2].is_dir()
            assert js("document.querySelectorAll('.rail-projects > ul > li').length===2")
            print("Nested project retained after parent unmount; active project returned to primary.", flush=True)
        finally:
            view.close()
            view.setUrl(QUrl("about:blank"))
            wait(150)
            handle.stop()
            assert not handle.thread.is_alive(), "project cleanup raced a live HTTP server"

