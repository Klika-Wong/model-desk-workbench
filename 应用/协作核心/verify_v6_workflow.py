"""Qt workflow acceptance in a temporary Git project.

Default: deterministic failure/rejection/recovery with an offline executor.
--live-codex: one real gpt-6-astra/high call, GUI acceptance and worktree merge.
Run with the desktop .runtime Python after building 前端v6.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "桌面程序"))
sys.path.insert(0, str(ROOT / "协作核心"))

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from v6_window import WorkbenchV6Window


def pause(milliseconds=100):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def verify(live=False):
    base = Path(os.environ.get("WORKBENCH_VERIFY_DIR") or Path.home() / "AppData/Local/Temp/opencode")
    base.mkdir(parents=True, exist_ok=True)
    temp = tempfile.TemporaryDirectory(prefix="v6-workflow-", dir=base)
    project = Path(temp.name) / "project"
    project.mkdir()
    def git(*args):
        return subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    git("init")
    git("config", "user.name", "V6 Acceptance")
    git("config", "user.email", "v6@localhost")
    git("config", "commit.gpgsign", "false")
    (project / ".gitignore").write_text(".workbench/\n.workbench-memory/\n.workbench-connector/\n", encoding="utf-8")
    (project / "README.md").write_text("# Temporary V6 workflow acceptance\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "baseline")

    app = QApplication.instance() or QApplication([])
    if live:
        win = WorkbenchV6Window(project)
    else:
        # A clean Windows runner has no Codex installation. Advertise only
        # the fixture host to the real server when using the offline executor.
        from functools import partial
        from unittest.mock import patch
        from v6_server import ServerHandle
        with patch("v6_window.ServerHandle", partial(ServerHandle, hosts_override={"codex": True})):
            win = WorkbenchV6Window(project)
    win.resize(1440, 980)
    manager = win.server.app.state.service.context()["runs"]
    store = manager.store
    errors, invocations = [], []
    original_console = win.page.javaScriptConsoleMessage
    def console(level, message, line, source):
        if "Error" in str(level):
            errors.append(message)
        original_console(level, message, line, source)
    win.page.javaScriptConsoleMessage = console
    def fake(selection, cwd, prompt, emit, cancel_event, **kwargs):
        kwargs["on_handoff"]()
        invocations.append(prompt)
        (cwd / "proof.txt").write_text("V6_WORKFLOW_OK\n", encoding="utf-8")
        emit("stdout", "V6_WORKFLOW_OK")
        if "RECOVERY-UNKNOWN" in prompt:
            return dict(ok=False, output="artifact written", error="fixture stream closed", result_unknown=True)
        if "RECOVERY-FAIL" in prompt and "[本轮重做要求" not in prompt:
            return dict(ok=False, output="partial", error="fixture failure")
        return dict(ok=True, output="V6_WORKFLOW_OK", usage=dict(input_tokens=3, output_tokens=2))
    if not live:
        manager.executor = fake
    store.save_workflow(dict(enforce_model_call_limit=True, max_model_calls=1 if live else 12))
    win.show()

    def js(script):
        result = []
        loop = QEventLoop()
        win.page.runJavaScript("JSON.stringify((() => {" + script + "})())",
                               lambda value: (result.append(value), loop.quit()))
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        assert result and isinstance(result[0], str), f"JavaScript did not return: {script}"
        return json.loads(result[0])

    def until(predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            pause()
        raise AssertionError("Condition timed out")

    def click(text, selector="button"):
        until(lambda: js(f"""return [...document.querySelectorAll({json.dumps(selector)})]
            .some(b => !b.disabled && (b.getAttribute("aria-label") === {json.dumps(text)} ||
                                      b.textContent.trim() === {json.dumps(text)}));"""))
        found = js(f"""const button = [...document.querySelectorAll({json.dumps(selector)})]
          .find(b => b.getAttribute("aria-label") === {json.dumps(text)} || b.textContent.trim() === {json.dumps(text)});
          if (!button || button.disabled) return false;
          button.scrollIntoView({{block:'nearest'}}); button.click(); return true;""")
        assert found, f"Button unavailable: {text}"
        pause()

    def fill(label, value):
        # A server-side transition may precede React rendering its controls.
        selector = json.dumps(f'[aria-label="{label}"]')
        until(lambda: js(f"return !!document.querySelector({selector} + ':enabled');"))
        assert js(f"""const node = document.querySelector({json.dumps(f'[aria-label="{label}"]')});
          if (!node) return false;
          const proto = node.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype :
            node.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
          Object.getOwnPropertyDescriptor(proto, 'value').set.call(node, {json.dumps(value)});
          node.dispatchEvent(new Event(node.tagName === 'SELECT' ? 'change' : 'input', {{bubbles:true}}));
          return true;"""), label
        pause()

    def current(rid):
        return store.get_run(rid)

    def finished(rid, state, timeout=15):
        until(lambda: current(rid)["state"] == state, timeout)
        # Complete the tiny tail after run_updated before clicking another action.
        until(lambda: not manager.threads.get(rid) or not manager.threads[rid].is_alive())
        until(lambda: js(f"return document.querySelector('.execution-meta .badge')?.textContent !== '运行中';"))
        pause()

    def dispatch(prompt):
        before = {r["run_id"] for r in store.list_runs()}
        if js("return document.querySelector('.composer-body').hidden;"):
            click("展开指令")
        if not js("return !!document.querySelector('[aria-label=预期产物]');"):
            click("多阶段 DAG")
            fill("预期产物", "proof.txt")
        fill("任务说明", prompt)
        click("预览派发", ".dispatch")
        assert js("return document.querySelector('.confirm-prompt-pre')?.innerText.includes('proof.txt');")
        assert {r["run_id"] for r in store.list_runs()} == before
        click("取消", ".confirm-actions button")
        assert {r["run_id"] for r in store.list_runs()} == before
        assert js("const t=document.querySelector('[aria-label=任务说明]'); t.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true,bubbles:true})); return true;")
        until(lambda: js("return !!document.querySelector('.confirm-dispatch');"))
        click("确认派发", ".confirm-dispatch")
        until(lambda: any(r["run_id"] not in before for r in store.list_runs()))
        return next(r["run_id"] for r in store.list_runs() if r["run_id"] not in before)

    report = {"mode": "live-codex-high" if live else "offline", "checks": []}
    try:
        until(lambda: js("return !!document.querySelector('.connection.online');"), 25)
        click("任务执行", ".workspace-tabs button")
        until(lambda: js("return !!document.querySelector('.connection.online') && !!document.querySelector('.composer select[aria-label=\"执行宿主\"] option[value=\"codex\"]');"), 25)
        pause(500)
        win.grab().save(str(base / "compose.png"))
        fill("执行宿主", "codex")
        fill("型号", "gpt-6-astra")
        fill("思考档次", "high")
        click("多阶段 DAG")
        fill("预期产物", "proof.txt")
        # Disable failover: a live acceptance should make exactly one model call.
        js("const boxes = document.querySelectorAll('.composer-options input'); if (boxes[1].checked) boxes[1].click(); return true;")
        pause()
        if live:
            rid = dispatch("This is a tiny acceptance test in a disposable Git worktree. "
                           "Create exactly one UTF-8 file proof.txt containing V6_WORKFLOW_OK followed by a newline. "
                           "Read it back to verify. Do not edit any other file. Reply with a short completion summary.")
            try:
                until(lambda: current(rid)["state"] in ("submitted", "failed", "pending_recovery", "cancelled"), 150)
            except AssertionError:
                raise AssertionError("真实执行超过验收时限")
            if current(rid)["state"] != "submitted":
                raise AssertionError(current(rid)["stages"][0]["error"] or current(rid)["state"])
            finished(rid, "submitted")
            stage = current(rid)["stages"][0]
            assert stage["applied_config"]["host"] == "codex"
            assert stage["applied_config"]["model"] == "gpt-6-astra"
            assert stage["applied_config"]["effort"] == "high"
            assert Path(current(rid)["worktree_path"], "proof.txt").read_text(encoding="utf-8").strip() == "V6_WORKFLOW_OK"
            assert not (project / "proof.txt").exists()
            report["usage"] = stage["usage"]
            report["checks"].append("real Codex high submitted isolated artifact")
        else:
            rid = dispatch("RECOVERY-REJECT: write proof.txt")
            finished(rid, "submitted")
            fill("验收备注或退回原因", "保留产物，补充核对")
            click("退回重做")
            until(lambda: current(rid)["state"] == "rejected")
            fill("重做或恢复说明", "按退回意见完成修正")
            win.grab().save(str(base / "v6_recovery_controls.png"))
            click("重新执行此阶段")
            finished(rid, "submitted")
            stage = current(rid)["stages"][0]
            assert stage["attempt"] == 2 and stage["attempt_history"][0]["state"] == "rejected"
            assert "保留产物，补充核对" in invocations[-1]
            report["checks"].append("GUI reject -> retry with feedback -> submitted/history")

            rid = dispatch("RECOVERY-FAIL: write proof.txt")
            finished(rid, "failed")
            fill("重做或恢复说明", "修复执行问题后继续")
            assert js("const box=document.querySelector('.stage-recovery input[type=checkbox]'); if(!box) return false; box.click(); return true;")
            pause()
            js("const el=document.querySelector('.stage-recovery select[aria-label=思考档次]'); el.value='low'; el.dispatchEvent(new Event('change',{bubbles:true})); return true;")
            pause()
            click("重新执行此阶段")
            finished(rid, "submitted")
            assert current(rid)["stages"][0]["attempt_history"][0]["state"] == "failed"
            assert current(rid)["stages"][0]["applied_config"]["effort"] == "low"
            report["checks"].append("GUI failure -> retry -> submitted")

            rid = dispatch("RECOVERY-UNKNOWN: write proof.txt")
            finished(rid, "pending_recovery")
            calls = len(invocations)
            fill("重做或恢复说明", "已核对 proof.txt 内容正确")
            click("恢复为待验收")
            finished(rid, "submitted")
            assert len(invocations) == calls
            report["checks"].append("GUI pending recovery -> submitted without replay")

        until(lambda: js("return !!document.querySelector('.review-pane .file-row');"))
        assert js("return document.querySelector('.decision .success-button').disabled;")
        js("document.querySelector('.review-pane .file-row').click(); return true;")
        until(lambda: js("return !!document.querySelector('.read-file input') && document.querySelector('.code-view').innerText.includes('V6_WORKFLOW_OK');"))
        js("document.querySelector('.read-file input').click(); return true;")
        until(lambda: js("return !document.querySelector('.decision .success-button').disabled;"))
        if not live:
            artifact = Path(current(rid)["worktree_path"]) / "proof.txt"
            original = artifact.read_bytes()
            artifact.write_text("CHANGED AFTER REVIEW", encoding="utf-8")
            click("刷新变更")
            until(lambda: js("return !!document.querySelector('.code-view')?.innerText.includes('CHANGED AFTER REVIEW') && !document.querySelector('.read-file input').checked && document.querySelector('.decision .success-button').disabled;"))
            artifact.write_bytes(original)
            click("刷新变更")
            until(lambda: js("return !!document.querySelector('.code-view')?.innerText.includes('V6_WORKFLOW_OK');"))
            assert js("const box=document.querySelector('.read-file input'); if(box.checked) return false; box.click(); return true;")
            report["checks"].append("Snapshot change invalidates file confirmations and blocks stale approval")
        pause(400)
        win.grab().save(str(base / "review.png"))
        fill("验收备注或退回原因", "已检查真实文件内容与 Diff")
        assert js("const box = document.querySelector('.acceptance input[type=checkbox]'); if (!box) return false; box.click(); return true;")
        pause()
        click("验收通过")
        until(lambda: current(rid)["state"] == "accepted", 40)
        until(lambda: current(rid).get("worktree_closed"), 10)
        assert current(rid)["worktree_closed"]
        assert (project / "proof.txt").read_text(encoding="utf-8").strip() == "V6_WORKFLOW_OK"
        assert not errors, errors
        assert not js("return document.documentElement.scrollWidth > innerWidth;")
        report["checks"].append("GUI accepted -> merged artifact -> worktree cleaned")
        report["model_calls"] = len(store.ledger.export()["calls"])
        if live:
            assert report["model_calls"] == 1
        screenshot = base / ("v6_live_workflow.png" if live else "v6_recovery_workflow.png")
        win.grab().save(str(screenshot))
        report.update(ok=True, screenshot=str(screenshot), js_errors=errors)
    except Exception as exc:
        report.update(ok=False, error=str(exc))
        report["runs"] = [
            dict(state=r["state"], stages=[dict(state=s["state"], error=s["error"], usage=s["usage"],
                                               requested=s["requested_config"], applied=s["applied_config"])
                                         for s in r["stages"]])
            for r in store.list_runs()
        ]
        raise
    finally:
        for run in store.list_runs():
            if any(s["state"] in ("running", "reviewing") for s in run["stages"]):
                manager.cancel(run["run_id"], "验收脚本结束")
                manager.wait(run["run_id"], timeout=15)
        win.close()
        if win.server.thread.is_alive():
            win.server.stop()
        until(lambda: not win.server.thread.is_alive(), 15)
        assert not win.server.thread.is_alive(), "server did not close"
        (base / ("v6_live_workflow.json" if live else "v6_recovery_workflow.json")).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.cleanup()
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live-codex", action="store_true", help="Make one real Codex high call")
    args = parser.parse_args()
    result = verify(args.live_codex)
    print(json.dumps(result, ensure_ascii=False, indent=2))
