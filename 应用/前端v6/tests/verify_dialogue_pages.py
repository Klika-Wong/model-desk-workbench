"""Qt WebEngine over the real V6 API, with isolated tasks, no model or knowledge writes."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlencode

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
dist = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(dist.parent / "tests"))
import verify_project_navigation as ui

TRANSCRIPT = "document.querySelector('#project-chat .agy-transcript')"
TASK = "#project-chat .agy-chat > header:first-child select"
DRAFT = "#project-chat .agy-chat form textarea"
LONG = "a" * 16383 + "🙂" + "二" * 16384 + "结尾"


def seed(store):
    exchange = store.ledger.exchange
    primary, other = [exchange.enqueue(name, "fixture goal", ["proof.txt"], ["check"])["id"]
                      for name in ("Long fixture", "Other fixture")]
    turns = [(f"{i:032x}", primary, "pending" if i == 65 else "completed", f"question-{i}",
              LONG if i == 64 else "" if i == 65 else f"answer-{i}") for i in range(1, 66)]
    turns.append((f"{66:032x}", other, "completed", "different task", "isolated reply"))
    with store.connect(write=True) as db:
        db.executemany("""INSERT INTO task_dialogue_turns
            (id,task,host,role,model,scope,native,status,question,answer,receipt,changed,usage)
            VALUES(?,?,'codex','chat','test','local','session',?,?,?,'{}','[]','{}')""", turns)
    return primary, other


def choose(selector, value):
    element = f"document.querySelector({json.dumps(selector)})"
    ui.until(f"[...({element}?.options || [])].some(o=>o.value==={json.dumps(value)})")
    ui.js(f"""{{const el={element}; el.value={json.dumps(value)};
        el.dispatchEvent(new Event('change',{{bubbles:true}}));}}""")


def page(first, last):
    expected = json.dumps(list(range(first, last + 1)), separators=(",", ":"))
    ui.until(f"""JSON.stringify(Array.from(document.querySelectorAll('#project-chat article[data-turn-seq]'),
        a=>Number(a.dataset.turnSeq)))==='{expected}'""")
    assert last - first < 12


def go(action):
    button = f"""document.querySelector('.dialogue-pages [data-page="{action}"]')"""
    ui.until(f"{button}?.disabled===false")
    ui.js(button + ".click()")


def check(service, store, primary, other):
    original = service.dispatch
    queries, saves = [], []
    delayed, started, release = threading.Event(), threading.Event(), threading.Event()

    def observe(method, path, query, data):
        if path == "knowledge/save" and method == "POST":
            saves.append(data.get("text") == LONG)
            return {}
        result = original(method, path, query, data)
        if path == "workspace/task-dialogue" and method == "GET" and query.get("host") == "codex":
            queries.append(dict(query))
            if delayed.is_set() and "before" in query:
                started.set()
                release.wait(5)
        return result

    with patch.object(service, "dispatch", observe):
        ui.until("!!document.querySelector('[aria-controls=project-chat]')")
        ui.js("document.querySelector('[aria-controls=project-chat]').click()")
        choose("#project-chat .project-chat-heading select", "codex")
        choose(TASK, primary)
        page(54, 65)
        assert queries[0].get("limit") == "12"
        ui.js(f"""{{const el=document.querySelector('{DRAFT}');
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'draft-one');
            el.dispatchEvent(new Event('input',{{bubbles:true}}));}}""")
        ui.until(f"document.querySelector('{DRAFT}').value==='draft-one'")
        go("older")
        page(42, 53)
        ui.js(f"{TRANSCRIPT}.scrollTop=93")
        ui.wait(80)
        top = ui.js(f"{TRANSCRIPT}.scrollTop")
        assert top > 0
        before = len(queries)
        with store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET status='completed',answer='finished-live' WHERE id=?",
                       (f"{65:032x}",))
        ui.until("!Array.from(document.querySelectorAll('#project-chat button')).some(b=>b.textContent==='查看最新一轮状态')")
        assert any(q.get("since") == "65" for q in queries[before:])
        page(42, 53)
        assert abs(ui.js(f"{TRANSCRIPT}.scrollTop") - top) <= 1
        for start, end in [(30, 41), (18, 29), (6, 17), (1, 5)]:
            go("older")
            page(start, end)
        assert ui.js("""document.querySelector('[data-page="older"]').disabled""")
        for start in (6, 18, 30, 42):
            go("newer")
            page(start, start + 11)
        assert abs(ui.js(f"{TRANSCRIPT}.scrollTop") - top) <= 1
        go("newer")
        page(54, 65)
        assert ui.js(f"{TRANSCRIPT}.textContent.includes('finished-live')")
        assert ui.js(f"document.querySelector('{DRAFT}').value==='draft-one'")
        print("PASS: 65 turns, bounded DOM, earlier/later pages, live updates and scroll restoration", flush=True)

        article = """document.querySelector('#project-chat article[data-turn-seq="64"]')"""
        answer = article + ".querySelector('.dialogue-answer').textContent"
        assert ui.js(f"Array.from({answer}).length===16384 && {answer}.endsWith('🙂')")
        for expected in ("二" * 3, "结尾"):
            ui.js(article + ".querySelector('.dialogue-parts button:last-child').click()")
            ui.until(f"{answer}.startsWith({json.dumps(expected)})")
        assert ui.js(f"{answer}==='结尾'")
        ui.js(article + ".querySelector('.dialogue-parts button:first-child').click()")
        ui.until(f"{answer}.startsWith('二')")
        ui.js(article + ".querySelector('span > button').click()")
        ui.until(f"{article}.textContent.includes('已保存到本地知识库')")
        assert saves == [True], "Saving a partial page must read the complete reply"
        assert {q.get("answer_offset") for q in queries if "turn_id" in q} == {"16384", "32768"}
        go("older")
        page(42, 53)
        go("latest")
        page(54, 65)
        ui.until(f"{TRANSCRIPT}.scrollHeight-{TRANSCRIPT}.scrollTop-{TRANSCRIPT}.clientHeight<2")
        print("PASS: Unicode boundaries, long answer navigation, complete save payload, jump to latest", flush=True)

        delayed.set()
        try:
            go("older")
            deadline = time.monotonic() + 4
            while not started.is_set() and time.monotonic() < deadline:
                ui.wait(40)
            assert started.is_set()
            choose(TASK, other)
            page(66, 66)
        finally:
            release.set()
        ui.wait(250)
        page(66, 66)
        assert ui.js(f"{TRANSCRIPT}.textContent.includes('isolated reply')")
        assert ui.js(f"document.querySelector('{DRAFT}').value===''")
        choose(TASK, primary)
        page(54, 65)
        assert ui.js(f"document.querySelector('{DRAFT}').value==='draft-one'")
        assert all(q.get("limit") == "12" or "answer_offset" in q for q in queries)
        print("PASS: late response cannot replace another task or overwrite its draft", flush=True)
        choose("#project-chat .project-chat-heading select", "antigravity")
        topic = "#project-chat .agy-chat select[aria-label='归属协作任务']"
        choose(topic, primary)
        ui.js(f"""{{const el=document.querySelector('{DRAFT}');
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(el,'draft-acy');
            el.dispatchEvent(new Event('input',{{bubbles:true}}));}}""")
        ui.until(f"document.querySelector('{DRAFT}').value==='draft-acy'")
        choose(topic, other)
        ui.wait(150)
        assert ui.js(f"document.querySelector('{DRAFT}').value===''"), "Antigravity draft crossed tasks"
        choose(topic, primary)
        ui.until(f"document.querySelector('{DRAFT}').value==='draft-acy'")
        print("PASS: Antigravity drafts isolated across tasks",flush=True)


if __name__ == "__main__":
    assert (dist / "index.html").is_file()
    app = ui.QApplication([])
    with tempfile.TemporaryDirectory(prefix="dialogue-qt-") as folder, \
            patch("workspace_hub.import_desktop_projects"), patch("project_setup.setup", return_value={}), \
            patch("v6_server.recover_stage_context"):
        project = Path(folder).resolve() / "Fixture"
        project.mkdir()
        (project / "proof.txt").write_text("fixture", encoding="utf8")
        handle = ui.ServerHandle(project, dist_dir=dist, hosts_override={}, sessions_root=Path(folder) / "sessions")
        service = handle.app.state.service
        store = service.context()["store"]
        tasks = seed(store)
        view = ui.view = ui.QWebEngineView()
        view.resize(1280, 780)
        view.show()
        handle.start()
        try:
            view.load(ui.QUrl(f"http://127.0.0.1:{handle.port}/?" + urlencode(dict(nonce=handle.auth_nonce))))
            check(service, store, *tasks)
        finally:
            view.close()
            view.setUrl(ui.QUrl("about:blank"))
            ui.wait(250)
            handle.stop()
            assert not handle.thread.is_alive()
