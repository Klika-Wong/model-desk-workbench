"""Used by verify_idle_window.py --standby [--real-delay] with disposable fixtures."""
import time
import json
from unittest.mock import patch


def verify(window, ui, real_delay):
    from workbench_resources import ResourceMonitor
    ui.view = window.view
    page = window.page
    policy = window._standby
    svc = window.server.app.state.service
    def until(condition, label, seconds=12):
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, label
            ui.wait(120)
    def home():
        until(lambda: window._usage_page_ready and page.renderProcessPid() > 0, "ready")
        ui.until("!!document.querySelector('.hub-path')")
        until(lambda: len(svc.context()['bus'].clients)==1, "SSE not connected")
        ui.wait(800)
    def sample(label):
        pid = page.renderProcessPid()
        tree = ResourceMonitor(renderer_pids=[pid] if pid else []).snapshot()
        assert not tree['partial']
        print(json.dumps(dict(tag=label, elapsed=round(time.monotonic()-start,2),
              pid=pid, private=tree['private_mb'], processes=tree['process_count'],
              state=page.lifecycleState().name, clients=len(svc.context()['bus'].clients))), flush=True)
        return tree
    def probe():
        window.hide()
        ui.wait(1100)
        policy.probe()
        ui.wait(1300)
    def must_stay(pid):
        assert not policy.asleep and page.renderProcessPid() == pid
        window.usage_tray.restore()
        home()
    start = time.monotonic()
    home()
    pid = page.renderProcessPid()
    sample("home")
    if not real_delay:
        for feed in (None, dict(activity=[dict(status='running')],items=[]),dict(activity=[],items=[{}])):
            with patch.object(svc,'activity_feed',return_value=feed):
                # Only the standby check needs this artificial feed.
                window.hide()
                policy.probe()
                window.usage_tray.restore()
            must_stay(pid)
        window.hide()
        ui.wait(700)
        policy.probe()
        window.usage_tray.restore()
        must_stay(pid)
        print("PASS interrupted sleep",flush=True)
    if real_delay:
        ui.js("document.querySelector('#project-chat-toggle').click()")
        ui.until("!!document.querySelector('#project-chat textarea')")
        ui.wait(500)
        ui.js("""{const box=document.querySelector('#project-chat textarea');
          Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(box,'timed fixture');
          box.dispatchEvent(new Event('input',{bubbles:true}));}""")
        ui.wait(250)
        ui.js("document.querySelector('.project-chat-heading button').click()")
        ui.until("!document.querySelector('#project-chat')")
        ui.wait(350)
    for iteration in range(1 if real_delay else 3):
        pid = page.renderProcessPid()
        if iteration == 1:
            ui.js("document.querySelector('[data-workspace=\"3\"]').click()")
            ui.until("document.querySelectorAll('.memory-table tbody tr').length===50")
            ui.js("document.querySelector('[data-view-canvas]').click()")
            ui.until("!!document.querySelector('.react-flow__node-memory')")
            ui.wait(900)
            ui.js("document.querySelector('[data-workspace=\"0\"]').click()")
            ui.until("!document.querySelector('.react-flow') && !!document.querySelector('[data-idle-home]')")
            home()
        window.hide()
        ui.wait(1700)
        safe = ui.js(("typeof window.__wbMaySleep?.(%s,true)==='string'" if real_delay else
                      "window.__wbMaySleep?.(%s)") % svc.project_epoch)
        if safe is not True:
            print(ui.js("""JSON.stringify([document.hidden,!!document.querySelector('[data-idle-home]'),
              !!document.querySelector('[data-idle-hub]'),!!document.querySelector('[data-idle-terminal]'),
              document.documentElement.dataset.desktopSave,!!document.documentElement.dataset.streamSeen,
              !!document.querySelector('details[open],.toast,.pending-permissions,.loading-state'),document.getSelection()?.isCollapsed])"""), flush=True)
            window.usage_tray.restore()
            raise AssertionError("clean page unexpectedly protected")
        sample("before")
        if real_delay:
            started=time.monotonic()
            while not policy.asleep and time.monotonic()-started<620:
                ui.wait(500)
            waited=time.monotonic()-started+1.7
            assert any(target-1 <= waited <= target+18 for target in (180,300,600)), waited
            print(json.dumps(dict(actual_hide_seconds=round(waited,2))),flush=True)
        else:
            policy.probe()
        until(lambda: policy.asleep and not page.renderProcessPid(), "renderer not discarded", 95 if real_delay else 8)
        until(lambda: not svc.context()['bus'].clients, "stream not closed")
        ui.wait(1200)
        assert sample("released")['process_count']==1
        then = time.monotonic()
        window.usage_tray.restore()
        until(lambda: window._usage_page_ready and page.renderProcessPid() > 0, "reload")
        ui.until("!!document.querySelector('.hub-path')")
        print(json.dumps(dict(restore_ms=round((time.monotonic()-then)*1000))),flush=True)
        home()
        assert page.renderProcessPid()!=pid and ui.js("document.wasDiscarded")
        assert sample("restored")['process_count']==2
    if real_delay:
        ui.js("document.querySelector('#project-chat-toggle').click()")
        ui.until("document.querySelector('#project-chat textarea')?.value==='timed fixture'")
        assert policy.pending_drafts is None and window.view.isEnabled()
        print("PASS timed draft restore",flush=True)
        return
    def chat(expected, new=None):
        ui.js("document.querySelector('#project-chat-toggle').click()")
        ui.until("!!document.querySelector('#project-chat textarea')")
        ui.wait(300)
        assert ui.js("document.querySelector('#project-chat textarea').value") == expected, "draft mismatch"
        if new is not None:
            ui.js("""{const box=document.querySelector('#project-chat textarea');
                Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(box,%s);
                box.dispatchEvent(new Event('input',{bubbles:true}));}""" % json.dumps(new))
            ui.wait(180)
        ui.js("document.querySelector('.project-chat-heading button').click()")
        ui.until("!document.querySelector('#project-chat')")
        ui.wait(250)

    def switch(index):
        label = json.dumps("Project" + str(index))
        ui.js("""Array.from(document.querySelectorAll('.rail-projects .directory-select'))
            .find(button=>button.querySelector('strong')?.textContent===%s).click()""" % label)
        ui.until("document.querySelector('[data-idle-hub] .hub-path')?.textContent.endsWith(%s)" % label)
        home()

    draft0 = "夹具🙂\nquotes ' \"\\  <tag> \u2028 test"
    draft1 = "second fixture " * 800
    chat("",draft0)
    switch(1)
    chat("",draft1)
    switch(0)
    chat(draft0)
    pid = page.renderProcessPid()
    probe()
    if not policy.asleep:
        print("veto diagnostics", page.recommendedState().name, policy._eligible(),
            ui.js("""JSON.stringify([!!document.querySelector('[data-idle-home]'),
                 !!document.querySelector('[data-idle-hub]'),!!document.querySelector('[data-idle-terminal]'),
                 document.getSelection()?.isCollapsed,typeof window.__wbMaySleep?.(%d,true)])""" % svc.project_epoch),flush=True)
    assert policy.asleep and not page.renderProcessPid() and policy.pending_drafts
    sample("with_drafts")
    window.usage_tray.restore()
    home()
    assert page.renderProcessPid()!=pid and policy.pending_drafts is None and window.view.isEnabled()
    chat(draft0)
    switch(1)
    chat(draft1)
    switch(0)
    chat(draft0, "Z"*270000)
    pid=page.renderProcessPid()
    probe()
    must_stay(pid)
    assert not policy.pending_drafts
    chat("Z"*270000,"")
    print("PASS two isolated drafts across renderer restart, oversized text vetoed",flush=True)
