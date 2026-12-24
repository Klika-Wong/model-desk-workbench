"""Offline ACP messages, genuine backend and native tray. No external model calls."""
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
app_dir = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(app_dir / "协作核心"), str(app_dir / "桌面程序")]
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtTest import QTest
from usage_tray import UsageTray
from v6_server import create_app


def check():
    app = QApplication.instance() or QApplication([])
    if os.name == 'nt' and app.platformName() == 'offscreen':
        from PySide6.QtGui import QFontDatabase, QFont
        for name in ("msyh.ttc","msyhbd.ttc","segoeui.ttf","seguisb.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / "Fonts" / name))
        app.setFont(QFont("Microsoft YaHei UI", 10))
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "模型工作台数据"
        root.mkdir()
        service = create_app(root, hosts_override={}).state.service
        host = QWidget()
        chat = service.context()["agy"]
        chat.session = "test-session"
        chat.state.update(phase="ready", model="gemini-4-carbon-medium", models=[dict(id="gemini-4-carbon-medium")])
        with patch.object(chat,"send") as send, patch("antigravity_acp.check_personal_route"), patch.object(UsageTray,"refresh"):
            tray = UsageTray(host,service)
            def offer(n, kind="execute"):
                chat.incoming(dict(method="session/request_permission", id=n, params=dict(sessionId=chat.session,
                    toolCall=dict(kind=kind,toolCallId=f"read-{n}",title="读取任务文件 · " + str(n)),
                    options=[dict(optionId="one", name="Allow",kind="allow_once"),
                             dict(optionId="no",name="Reject",kind="reject_once")])))
                tray.refresh_activity(notify=False)
            def finish():
                for _ in range(150):
                    QTest.qWait(20)
                    if tray.in_flight is None:
                        return
                raise AssertionError("approval timeout")
            try:
                chat.action("prompt",dict(session=chat.session,model="gemini-4-carbon-medium",text="fixture"))
                chat.update(dict(sessionUpdate="tool_call",toolCallId="read",title="检查任务队列与验收记录",status="completed"))
                offer(41)
                offer(42)
                tray.open_panel()
                tray.render(dict(day="2026-12-21",calls=837,input=90000000,output=5634341,input_known=True,output_known=True,
                    complete=837, errors=[],companies=[dict(models=[dict(model=m,calls=n,host="Codex",complete=n,
                        input=2000000 if m=="codex-auto-review" else 0,
                        output=50000 if m=="codex-auto-review" else 0) for m,n in
                        [("gpt-6.3-astra",505),("codex-auto-review",297),("step-5",20),("Gemini Carbon (Medium)",15)]])]))
                QTest.qWait(150)
                assert "gemini-4-carbon-medium" in tray.task_summary.text()
                assert "检查任务队列" in tray.progress_text.text() or "读取任务文件" in tray.progress_text.text(), tray.progress_text.text()
                assert tray.permission_box.isVisible() and tray.request_list.count()==2
                assert tray.request_body.toPlainText().splitlines()[0].endswith("41")
                assert tray.grant.isVisible() and tray.grant.isEnabled()
                if os.getenv("WORKBENCH_VERIFY_DIR"):
                    tray.grab().save(str(Path(os.environ["WORKBENCH_VERIFY_DIR"]) / "tray.png"))
                calls = send.call_count
                tray.request_list.setCurrentIndex(1)
                assert tray.progress_text.text().endswith("42")
                tray.grant.click()
                tray.grant.click()
                finish()
                assert send.call_count == calls + 1 and send.call_args.kwargs["id"] == 42
                assert send.call_args.kwargs["result"]["outcome"]["optionId"] == "one"
                assert not chat.progress()["granted"]
                assert len(tray.pending)==1 and tray.pending[0]["id"] == 41
                assert not tray.grant.isEnabled()
                QTest.qWait(620)
                chat.state["permissions"][0] = dict(chat.state["permissions"][0],receipt="replacement")
                tray.grant.click()
                finish()
                assert send.call_count == calls + 1 and tray.pending[0]["receipt"]=="replacement"
                QTest.qWait(620)
                tray.reject.click()
                finish()
                assert send.call_count==calls+2 and send.call_args.kwargs["result"]["outcome"]["optionId"]=="no"
                assert not tray.pending and not tray.permission_box.isVisible()
                assert tray.calls.text()=="837" and tray.tokens.text()=="95,634,341"
                assert "297" in tray.review_usage.text() and "540" in tray.review_usage.text()
                assert "2,050,000" in tray.review_usage.text() and "93,584,341" in tray.review_usage.text()
                assert "codex-auto-review" not in [r[0].toolTip() for r in tray.rank_rows]
                def save(name):
                    QTest.qWait(140)
                    if os.getenv("WORKBENCH_VERIFY_DIR"):
                        assert tray.grab().save(str(Path(os.environ["WORKBENCH_VERIFY_DIR"]) / name))

                def assert_stale(payload):
                    try:
                        service.dispatch("POST", "agy/pending", {}, payload)
                    except ValueError:
                        return
                    raise AssertionError("a stale or ineligible action was accepted")

                QTest.qWait(620)
                offer(43)
                offer(44)
                tray.step_button.click()
                assert tray.step_view.isVisible()
                assert "检查任务队列" in tray.step_view.toPlainText()
                assert "待授权" in tray.step_view.toPlainText()
                assert tray.grant_turn.isEnabled() and tray.grant_turn.isVisible()
                req = dict(tray.pending[0], choice="one", scope="turn", source="tray")
                for change in (dict(receipt="old"), dict(turn="old"), dict(session="old"), dict(choice="no"),
                               dict(choice="always"), dict(scope="permanent"), dict(title="old")):
                    assert_stale(req | change)
                assert not chat.progress()["granted"]
                assert not tray.feedback.isVisible()
                save("pending.png")
                calls = send.call_count
                tray.grant_turn.click()
                finish()
                assert chat.progress()["granted"] and chat.progress()["automatic"] == 1
                assert not tray.pending and tray.revoke.isVisible()
                assert send.call_count == calls+2
                offer(45)
                assert chat.progress()["automatic"] == 2 and not tray.pending
                assert [c.kwargs["id"] for c in send.call_args_list[-3:]] == [43,44,45]
                assert all(c.kwargs["result"]["outcome"]["optionId"]=="one" for c in send.call_args_list[-3:])
                assert "自动允许" in tray.step_view.toPlainText()
                assert "45" in tray.step_view.toPlainText()
                rev = {k:req[k] for k in ("session","project","workdir","turn","source")}
                rev["action"] = "revoke"
                assert_stale(rev | dict(turn="expired"))
                assert_stale(rev | dict(session="other"))
                assert chat.progress()["granted"]
                QTest.qWait(620)
                assert tray.revoke.isEnabled()
                save("granted.png")
                offer(46,"delete")
                assert len(tray.pending)==1 and not tray.grant_turn.isVisible()
                assert_stale(dict(tray.pending[0], choice="one", scope="turn", source="tray"))
                tray.reject.click()
                finish()
                QTest.qWait(620)
                assert tray.revoke.isVisible() and tray.revoke.isEnabled()
                tray.revoke.click()
                finish()
                assert not chat.progress()["granted"] and tray.revoke.isHidden()
                assert_stale(rev)
                QTest.qWait(620)
                calls = send.call_count
                offer(47)
                assert len(tray.pending)==1 and send.call_count == calls
                assert tray.grant_turn.isVisible()
                save("revoked.png")
                tray.grant_turn.click()
                finish()
                assert chat.progress()["granted"]
                chat.finished(dict(stopReason="end_turn"))
                tray.refresh_activity()
                assert not chat.progress()["granted"] and not tray.active_rows
                assert tray.step_view.isHidden() and tray.revoke.isHidden()
                QTest.qWait(620)
                chat.action("prompt",dict(session=chat.session,model="gemini-4-carbon-medium",text="next turn"))
                offer(48)
                assert not chat.progress()["granted"] and tray.pending[0]["id"]==48
                assert_stale(req)
                tray.grant_turn.click()
                finish()
                assert chat.progress()["granted"]
                assert_stale(rev)
                # Another project cannot inherit this grant or hide its revoke button.
                other = root / "Other"
                other.mkdir()
                second = service.context(other)["agy"]
                with patch.object(second, "send") as other_send:
                    second.session = "other-session"
                    second.state.update(phase="ready", model="fixture", models=[dict(id="fixture")])
                    second.action("prompt", dict(session=second.session,model="fixture",text="second"))
                    second.incoming(dict(method="session/request_permission",id=51,params=dict(
                        sessionId=second.session,toolCall=dict(kind="execute",toolCallId="tool51",title="Other step"),
                        options=[dict(optionId="one",name="Once",kind="allow_once")])))
                    QTest.qWait(620)
                    tray.refresh_activity(notify=False)
                    assert tray.task_list.count()==2 and tray.revoke.isVisible()
                    tray.task_list.setCurrentIndex(tray.task_list.findData(second.activity["turn"]))
                    assert tray.pending[0]["id"]==51 and not tray.revoke.isVisible()
                    assert not second.progress()["granted"] and other_send.call_count==1
                    tray.step_button.click()
                    assert "Other step" in tray.step_view.toPlainText() and "读取任务文件" not in tray.step_view.toPlainText()
                    tray.task_list.setCurrentIndex(tray.task_list.findData(chat.activity["turn"]))
                    assert tray.revoke.isVisible() and not tray.pending
                    tray.revoke.click()
                    finish()
                    assert not chat.progress()["granted"] and len(second.state["permissions"])==1
                    second.action("cancel", dict(session=second.session))
                    second.finished(dict(stopReason="cancelled"))
                chat.finished(dict(stopReason="end_turn"))
                print("PASS: turn grant, queue + later request, manual delete, revoke, stale turns, reset, per-project steps")
                tray.refresh_activity()
                assert not tray.active_rows
                print("PASS: progress, task routing, single approval, no double send, stale request, denial, usage and idle")
            finally:
                tray.stop()
                service.shutdown()
                host.close()


if __name__=="__main__":
    check()
