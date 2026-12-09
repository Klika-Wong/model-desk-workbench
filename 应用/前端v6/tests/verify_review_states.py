"""Qt WebEngine regressions for UI recovery, gateway modes and automatic terminal layout."""
import functools
import json
import queue
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import verify_mission_reading as fixture
import verify_project_navigation as ui


class ReviewFixture(fixture.Fixture):
    def respond(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlsplit(self.path).path
        if "/usage/" in route:
            return self.respond({"error": "fixture usage unavailable"}, 503)
        if route.endswith("/network/settings"):
            return self.respond(self.server.network)
        if route.endswith("/agy/state") and not self.server.chat_ready.is_set():
            return self.respond({"error": "fixture poll failed"}, 503)
        if route.endswith("/diff"):
            if self.server.diff is None:
                return self.respond({"error": "fixture diff failed"}, 503)
            return self.respond(self.server.diff)
        return super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path.endswith("/network/settings"):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.network["settings"] = data
            return self.respond(self.server.network)
        self.respond({"error": "unexpected action"}, 400)


def check(server, view):
    def click(selector):
        ui.until(f"!!document.querySelector({json.dumps(selector)})")
        ui.js(f"document.querySelector({json.dumps(selector)}).click()")
    def visible(text):
        ui.until(f"document.body.innerText.includes({json.dumps(text)})")
    def terminal(event, data):
        fixture.chunks.put(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
    def mode(value):
        ui.js(f"{{const s=document.querySelector('.network-form > .stack:not([hidden]) select'); s.value='{value}'; s.dispatchEvent(new Event('change',{{bubbles:true}}));}}")

    height = "document.querySelector('.bottom-terminal')?.clientHeight"
    ui.until(height + "===32")
    view.resize(980, 680)
    ui.until(height + "<40")
    click(".terminal-toggle")
    ui.until(height + ">=160 && " + height + "<=180")
    view.resize(1440, 900)
    ui.wait(200)
    view.resize(980, 680)
    ui.wait(200)
    assert ui.js(height + ">=160 && " + height + "<=180")
    view.resize(1440, 900)
    click("#project-chat-toggle")
    visible("fixture poll failed")
    server.chat_ready.set()
    ui.until("document.querySelector('.agy-chat')?.innerText.includes('已连接') && !document.querySelector('.agy-chat [role=alert]')")
    click(".project-chat-heading button")

    ui.js("window.dispatchEvent(new Event('workbench:gateway'))")
    click(".settings-index button:nth-child(2)")
    click(".network-form > .stack:not([hidden]) select")
    for target in ("system", "direct"):
        mode("local")
        ui.until("!!document.querySelector('.network-form > .stack:not([hidden]) input[type=number]')")
        ui.js("""{const p=document.querySelector('.network-form > .stack:not([hidden]) input[type=number]');
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(p,'0');
            p.dispatchEvent(new Event('input',{bubbles:true}));}""")
        ui.until("document.querySelector('.network-form > .settings-actions .primary').disabled")
        mode(target)
        ui.until("!document.querySelector('.network-form > .settings-actions .primary').disabled")
        click(".network-form > .settings-actions .primary")
        visible("本机设置已保存")
        ui.until("!document.querySelector('.network-form > .settings-actions .primary').disabled")
        assert server.network["settings"] == dict(mode=target, port=7890, gateway=False)

    click('button[data-workspace="1"]')
    click(".task-item:nth-child(18)")
    visible("本阶段暂无 Token 计量")
    click("button[title=展开变更审查]")
    visible("fixture diff failed")
    assert ui.js("document.querySelector('.success-button').disabled")
    server.diff = dict(files=[], diff="", content="")
    def refresh():
        ui.js("[...document.querySelectorAll('.acceptance button')].find(b=>b.textContent==='刷新变更').click()")
    refresh()
    visible("尚无可验收的变更快照")
    assert ui.js("document.querySelector('.success-button').disabled")
    server.diff["snapshot"] = "fixture-snapshot"
    refresh()
    ui.until("!document.querySelector('.success-button').disabled")
    visible("当前任务暂无可展示的文件差异")
    click(".review-pane .tabbar button:nth-child(2)")
    ui.until("!!document.querySelector('.file-tree') && !document.querySelector('.success-button')")
    click(".review-pane .tabbar button:first-child")
    ui.until("!!document.querySelector('.success-button') && !document.querySelector('.success-button').disabled")

    terminal("stream_reset", dict(runs=fixture.runs, terminal=dict(session_id="default", running=True, cwd="example")))
    visible("部分实时输出已省略")
    ui.until("document.querySelector('[aria-label=\"PowerShell 命令\"]').disabled")
    terminal("terminal_exit", dict(session_id="default", exit_code=0, cwd="example"))
    ui.until("!document.querySelector('[aria-label=\"PowerShell 命令\"]').disabled")


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    fixture.closed, fixture.chunks = threading.Event(), queue.Queue()
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(ReviewFixture, directory=str(dist)))
    server.network = dict(settings=dict(mode="system", port=7890, gateway=False), gateway_url="localhost")
    server.chat_ready, server.diff = threading.Event(), None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = ui.QApplication([])
    view = ui.view = ui.QWebEngineView()
    view.resize(1440, 900)
    view.show()
    view.load(ui.QUrl(f"http://127.0.0.1:{server.server_port}/"))
    try:
        check(server, view)
        print("PASS: terminal resize, chat reconnect, gateway save, review states, metering and SSE recovery")
    finally:
        fixture.closed.set()
        view.close()
        server.shutdown()
        server.server_close()
