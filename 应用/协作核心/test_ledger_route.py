"""Grant-aware delivery checks with no model calls."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ledger_route import SHARED_LEDGER_TOOLS, development_route, valid_role
from ledger_signals import note_write, pending_handoff, revision_hint, task_topic
import mcp_center
from task_dialogue import Turn, native_chat, shared_progress, task_context
from v6_store import V6Store

REAL_INSTALLED_LEDGER = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    / "PersonalWorkbench" / "handoff-ledger" / "0.4.0-b16e79c"
)


def _verified_payload(topic, rev, author, files, *, ok=True, verified=True):
    return dict(
        task_id=topic,
        revision=rev,
        author=author,
        receipt=dict(
            ok=ok,
            verified=verified,
            coverage="complete" if files else "empty",
            unchanged=list(files),
            changed=[],
            missing=[],
        ),
    )


class LedgerRouteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.store = V6Store(self.repo)
        (self.repo / "file.py").write_text("pass\n", encoding="utf8")
        self.task = self.store.ledger.exchange.enqueue("Local", "Demo", ["file.py"], ["Verify"])["id"]
        launcher = self.home / "handoff-ledger" / "0.4.0-b16e79c" / "serve.py"
        launcher.parent.mkdir(parents=True)
        launcher.touch()

        def record(host):
            names = ["task_handoff", "task_resume", "handoff_status"]
            return dict(
                name="ledger_" + host, enabled=True, hosts=[host], allowed=names,
                tools=[dict(name=n, readOnly=False) for n in names], kind="stdio",
                command=str(Path(sys.executable).with_name("python.exe")),
                args=["-I", "-B", "-X", "utf8", str(launcher), "--project", str(self.repo),
                      "--home", str(self.home), "serve", "--agent", host, "--instance", "author"],
            )

        self.entries = {"ledger_" + h: record(h) for h in mcp_center.HOSTS}
        for mock in (patch("mcp_center.settings_dir", return_value=self.home),
                     patch("mcp_center.load", return_value=self.entries)):
            mock.start()
            self.addCleanup(mock.stop)

    def test_host_route_and_revocation(self):
        topics = set()
        for host in mcp_center.HOSTS:
            route = task_context(self.store, self.task, host)["ledger-route"]
            self.assertIn("ledger_" + host, route)
            topics.add(route.split("task_id=")[1].split("。")[0])
        self.assertEqual(len(topics), 1)
        self.assertNotIn("ledger-route", task_context(self.store, self.task, "gemini"))
        self.assertNotIn("ledger-route", task_context(self.store, self.task, "codex", context_mode="no_memory"))
        self.entries["ledger_codex"]["enabled"] = False
        self.assertNotIn("ledger-route", task_context(self.store, self.task, "codex"))

    def test_separate_stages_and_policy(self):
        def check(**kw):
            return development_route(self.repo, "codex", self.task, stage=True, **kw)
        self.assertTrue(check())
        for flags in (dict(cwd=self.home), dict(isolated=True), dict(restricted=True), dict(explicit=True)):
            self.assertFalse(check(**flags))
        self.assertFalse(development_route(self.repo, "antigravity", self.task, stage=True))
        self.assertNotEqual(check(), development_route(self.repo, "codex", self.task))
        self.entries["ledger_codex"]["args"][6] = str(self.home)
        self.assertFalse(check())

    def test_dirty_files_and_real_writes_refresh_cached_route(self):
        def route():
            return task_context(self.store, self.task, "codex")["ledger-route"]
        before = route()
        topic = before.split("task_id=")[1].split("。")[0]
        (self.repo / "file.py").write_text("print(123)\n", encoding="utf8")
        dirty = route()
        self.assertNotEqual(dirty, before)
        key = mcp_center.scope(self.repo)
        mcp_center.config_path(key).parent.mkdir(parents=True, exist_ok=True)

        def record(old, new, summary, failed=False):
            note_write(key, "codex", "ledger_codex", "task_handoff",
                       dict(task_id=topic, revision=old, summary=summary),
                       SimpleNamespace(isError=failed, structuredContent=dict(task_id=topic, revision=new)))
        record(0, 1, None)
        record(0, 1, "attempt", True)
        record(0, 3, "bad receipt")
        self.assertEqual(dirty, route())
        record(1, 2, "done")
        record(0, 1, "delayed")
        self.assertIn("写回版本 2", route())
        self.assertIn("写回版本 2", task_context(self.store, self.task, "claude")["ledger-route"])

    def test_delta_cache_and_grant_loss(self):
        def start():
            return Turn(self.store, self.task, "codex", "demo", "继续", task_context(self.store, self.task))
        first = start()
        self.assertIn("ledger_codex", first.prompt)
        first.bind("local")
        first.finish("completed")
        second = start()
        self.assertNotIn("ledger_codex", second.prompt)
        second.finish("completed")
        self.entries["ledger_codex"]["allowed"].remove("task_handoff")
        self.assertIn("ledger-route", start().removed)

    def test_json_text_receipt(self):
        key = mcp_center.scope(self.repo)
        mcp_center.config_path(key).parent.mkdir(parents=True, exist_ok=True)

        def apply(text):
            result = SimpleNamespace(isError=False, structuredContent=None,
                                     content=[SimpleNamespace(type="text", text=text)])
            note_write(key, "codex", "ledger_codex", "task_handoff",
                       {"task_id": "demo", "summary": "saved", "revision": 3}, result)
            return revision_hint(key, "demo")
        self.assertEqual(apply("not-json"), 0)
        self.assertEqual(apply('{"task_id":"other","revision":4}'), 0)
        self.assertEqual(apply('{"task_id":"demo","revision":4}'), 4)

    def test_role_validation_and_mode_conflicts(self):
        for bad in ("", "author", "worker", "worker-123", "worker_1", "shared", "shared-1",
                    "shared_a", "Developer", "1dev", "../dev", "a" * 49):
            self.assertFalse(valid_role(bad), bad)
        for good in ("developer", "reviewer", "writer", "qa_lead-1"):
            self.assertTrue(valid_role(good), good)
        self.entries["ledger_codex"]["revision"] = "rev1"
        with self.assertRaises(ValueError):
            mcp_center.servers(self.repo, "codex", shared=True, role="developer")
        with self.assertRaises(ValueError):
            mcp_center.servers(self.repo, "codex", role="author")
        with self.assertRaises(ValueError):
            mcp_center.servers(self.repo, "codex", turn_ref="bad-ref")
        self.entries["ledger_codex"]["ledger_mode"] = "shared"
        with self.assertRaises(ValueError):
            mcp_center.servers(self.repo, "codex", role="developer")
        self.assertIn("共享连接安全模式", development_route(self.repo, "codex", self.task))
        self.entries["ledger_codex"]["ledger_mode"] = "role"
        self.entries["ledger_codex"]["role"] = "writer"
        self.assertIn("持久角色 writer", development_route(self.repo, "codex", self.task))

    def test_normal_in_turn_workflow_and_cancel_not_sent_revocation_boundaries(self):
        key = mcp_center.scope(self.repo)
        topic = task_topic(self.task)
        worker_a = "codex:worker-" + "a" * 32

        # 1. Cancelled, not_sent, unavailable, no_memory, read-only, and mid-turn revoked turns never create pending.
        for status_name, val in (("not_sent", "ns\n"), ("cancelled", "can1\n"),
                                 ("canceled", "can2\n"), ("unavailable", "unav\n")):
            t_skip = Turn(self.store, self.task, "codex", "demo", "试探", task_context(self.store, self.task, "codex"))
            (self.repo / "file.py").write_text(val, encoding="utf8")
            t_skip.finish(status_name)
            self.assertIsNone(pending_handoff(key, topic, "codex"), status_name)

        for ro_scope in ("read-only/default", '["repo","default","read-only"]', "read_only"):
            t_ro = Turn(self.store, self.task, "codex", "demo", "只读",
                        task_context(self.store, self.task, "codex"), scope=ro_scope)
            self.assertEqual(t_ro.ledger_ref, "")
            (self.repo / "file.py").write_text(f"ro={ro_scope}\n", encoding="utf8")
            t_ro.bind("s-ro")
            t_ro.finish("completed")
            self.assertIsNone(pending_handoff(key, topic, "codex"))

        t_nomem = Turn(self.store, self.task, "codex", "demo", "无记忆",
                       task_context(self.store, self.task, "codex", context_mode="no_memory"))
        (self.repo / "file.py").write_text("nomem = 1\n", encoding="utf8")
        t_nomem.bind("s-nomem")
        t_nomem.finish("completed")
        self.assertIsNone(pending_handoff(key, topic, "codex"))

        # Mid-turn grant revocation before finish must cancel tracking rather than falsely flagging a missed write.
        t_revoked = Turn(self.store, self.task, "codex", "demo", "中途撤权",
                         task_context(self.store, self.task, "codex"))
        (self.repo / "file.py").write_text("revoked = 1\n", encoding="utf8")
        self.entries["ledger_codex"]["allowed"].remove("task_handoff")
        t_revoked.bind(t_revoked.native or "s-revoked")
        t_revoked.finish("completed")
        self.assertIsNone(pending_handoff(key, topic, "codex"))
        self.entries["ledger_codex"]["allowed"].append("task_handoff")

        # 2. Normal automatic workflow: Turn gets correlation ID, saves verified receipt in-turn -> clean!
        t_ok = Turn(self.store, self.task, "codex", "demo", "正常开发", task_context(self.store, self.task, "codex"))
        self.assertTrue(t_ok.ledger_ref.startswith("hl-"))
        self.assertIn(t_ok.ledger_ref, t_ok.prompt)
        (self.repo / "file.py").write_text("clean_edit = 1\n", encoding="utf8")
        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=0, summary=f"done {t_ok.ledger_ref}", files=["file.py"]),
            SimpleNamespace(isError=False, structuredContent=_verified_payload(topic, 1, worker_a, ["file.py"])),
        )
        t_ok.bind(t_ok.native or "s-ok")
        t_ok.finish("completed")
        self.assertIsNone(pending_handoff(key, topic, "codex"))

    def test_missed_write_rejects_same_host_worker_b_and_partial_or_bare_payloads(self):
        extra = self.repo / "extra.py"
        extra.write_text("x = 1\n", encoding="utf8")
        task = self.store.ledger.exchange.enqueue(
            "Formal", "Attribution checks", ["file.py", "extra.py"], ["Verify"]
        )["id"]
        key = mcp_center.scope(self.repo)
        topic = task_topic(task)
        worker_a = "codex:worker-" + "1" * 32
        worker_b = "codex:worker-" + "2" * 32

        # Turn A (worker-A) modifies both declared files and finishes without handoff -> pending ref_a.
        t_a = Turn(self.store, task, "codex", "demo", "private-user-question",
                   task_context(self.store, task, "codex"))
        ref_a = t_a.ledger_ref
        (self.repo / "file.py").write_text("step = 1\n", encoding="utf8")
        extra.write_text("x = 2\n", encoding="utf8")
        t_a.visible("private-agent-answer")
        t_a.bind("s-codex")
        t_a.finish("completed")

        pending = pending_handoff(key, topic, "codex")
        self.assertIsNotNone(pending)
        self.assertEqual(pending["ref"], ref_a)
        self.assertEqual(pending["refs"], [ref_a])
        self.assertEqual(pending["changed_count"], 2)

        ctx_codex = task_context(self.store, task, "codex")
        self.assertIn(ref_a, ctx_codex["ledger-route"])
        self.assertEqual(json.loads(ctx_codex["progress"])["pending_handoff"]["refs"], [ref_a])

        # Raw text / filenames must never appear in .ledger.sqlite3.
        raw_db = mcp_center.config_path(key).with_suffix(".ledger.sqlite3").read_bytes()
        for secret in (b"private-user-question", b"private-agent-answer",
                       b"file.py", b"extra.py", task.encode()):
            self.assertNotIn(secret, raw_db)

        # Turn C creates a SECOND distinct pending item ref_c on the same host (editing extra.py again).
        t_c = Turn(self.store, task, "codex", "demo", "第二轮遗漏", task_context(self.store, task, "codex"))
        ref_c = t_c.ledger_ref
        self.assertNotEqual(ref_a, ref_c)
        extra.write_text("x = 3\n", encoding="utf8")
        t_c.finish("completed")
        self.assertEqual(pending_handoff(key, topic, "codex")["refs"], [ref_a, ref_c])

        # 1) Same-host independent connection worker-B saving the SAME files on SAME topic WITHOUT ref_a/ref_c
        #    updates numeric revision_hint to 1, but MUST NOT clear worker-A or Turn C!
        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=0, summary="worker-B unrelated save", files=["file.py", "extra.py"]),
            SimpleNamespace(isError=False,
                            structuredContent=_verified_payload(topic, 1, worker_b, ["file.py", "extra.py"])),
        )
        self.assertEqual(revision_hint(key, topic), 1)
        self.assertEqual(pending_handoff(key, topic, "codex")["refs"], [ref_a, ref_c])

        # 2) Bare payload with only {task_id, revision} (EVEN IF summary carries ref_a!) updates numeric hint
        #    to 2, but MUST NOT clear pending items!
        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=1, summary=f"bare receipt {ref_a} {ref_c}"),
            SimpleNamespace(isError=False, structuredContent=dict(task_id=topic, revision=2)),
        )
        self.assertEqual(revision_hint(key, topic), 2)
        self.assertEqual(pending_handoff(key, topic, "codex")["refs"], [ref_a, ref_c])

        # 3) Payload missing verified=True, missing valid author, or from another host (claude) MUST NOT clear!
        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=2, summary=f"unverified {ref_a}", files=["file.py", "extra.py"]),
            SimpleNamespace(isError=False,
                            structuredContent=_verified_payload(topic, 3, worker_a, ["file.py", "extra.py"],
                                                                ok=True, verified=False)),
        )
        self.assertEqual(pending_handoff(key, topic, "codex")["refs"], [ref_a, ref_c])

        note_write(
            key, "claude", "ledger_claude", "task_handoff",
            dict(task_id=topic, revision=3, summary=f"other host {ref_a}", files=["file.py", "extra.py"]),
            SimpleNamespace(isError=False,
                            structuredContent=_verified_payload(topic, 4, "claude:worker-" + "3" * 32,
                                                                ["file.py", "extra.py"])),
        )
        self.assertEqual(pending_handoff(key, topic, "codex")["refs"], [ref_a, ref_c])

        # 4) Correlated verified receipt referencing ONLY ref_a (with partial file coverage first, then full)
        #    clears ONLY ref_a and does NOT falsely clear ref_c!
        # Make the partial receipt unambiguously newer than both writes.
        import time
        with patch("ledger_signals.time.time", return_value=time.time() + 60):
            note_write(
                key, "codex", "ledger_codex", "task_handoff",
                dict(task_id=topic, revision=4, summary=f"partial {ref_a}", files=["file.py"]),
                SimpleNamespace(isError=False,
                                structuredContent=_verified_payload(topic, 5, worker_a, ["file.py"])),
            )
        self.assertEqual(pending_handoff(key, topic, "codex")["ref"], ref_c)
        self.assertEqual(pending_handoff(key, topic)[0]["refs"], [ref_a, ref_c])
        self.assertEqual(pending_handoff(key, topic, "codex")["refs"], [ref_a, ref_c])

        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=5, summary=f"finish {ref_a}", files=["file.py", "extra.py"]),
            SimpleNamespace(isError=False,
                            structuredContent=_verified_payload(topic, 6, worker_a, ["file.py", "extra.py"])),
        )
        still_c = pending_handoff(key, topic, "codex")
        self.assertIsNotNone(still_c)
        self.assertEqual(still_c["refs"], [ref_c])
        self.assertEqual(still_c["changed_count"], 1)

        # 5) Correlated verified receipt via launcher turn_ref=ref_c (or progress field) clears ref_c!
        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=6, summary="finish second turn", files=["extra.py"]),
            SimpleNamespace(isError=False,
                            structuredContent=_verified_payload(topic, 7, worker_b, ["extra.py"])),
            turn_ref=ref_c,
        )
        self.assertIsNone(pending_handoff(key, topic, "codex"))
        cleaned = task_context(self.store, task, "codex")
        self.assertNotIn("待补交接", cleaned["ledger-route"])
        self.assertNotIn("pending_handoff", json.loads(cleaned["progress"]))

        # 6) Mid-turn write followed by another un-handed-off edit in the SAME turn is still caught.
        t_trail = Turn(self.store, task, "codex", "demo", "收尾再改", task_context(self.store, task, "codex"))
        (self.repo / "file.py").write_text("step = 2\n", encoding="utf8")
        note_write(
            key, "codex", "ledger_codex", "task_handoff",
            dict(task_id=topic, revision=7, summary=f"mid-turn {t_trail.ledger_ref}", files=["file.py"]),
            SimpleNamespace(isError=False,
                            structuredContent=_verified_payload(topic, 8, worker_a, ["file.py"])),
        )
        (self.repo / "file.py").write_text("step = 3\n", encoding="utf8")
        t_trail.finish("completed")
        trailing = pending_handoff(key, topic, "codex")
        self.assertIsNotNone(trailing)
        self.assertEqual(trailing["since_revision"], 8)

    def test_reconcile_settles_missed_write_unless_revoked(self):
        key = mcp_center.scope(self.repo)
        topic = task_topic(self.task)
        turn = Turn(self.store, self.task, "codex", "demo", "中断前修改", task_context(self.store, self.task, "codex"))
        turn.bind("s-reconcile")
        (self.repo / "file.py").write_text("interrupted = True\n", encoding="utf8")
        res = native_chat(self.store, dict(host="codex", task_id=self.task, action="reconcile", turn_id=turn.id), None)
        self.assertEqual(res["status"], "reconciled")
        self.assertEqual(pending_handoff(key, topic, "codex")["ref"], turn.ledger_ref)

    def test_hot_turn_sends_only_dynamic_signals_and_resends_full_on_identity_or_mode_change(self):
        from context_policy import context_stats
        key = mcp_center.scope(self.repo)
        mcp_center.config_path(key).parent.mkdir(parents=True, exist_ok=True)
        for h in mcp_center.HOSTS:
            self.entries["ledger_" + h]["revision"] = "rev-init"
        topic = task_topic(self.task)
        worker = "antigravity:worker-" + "a" * 32

        def run_turn(msg, *, conn="conn-1", finish_status="completed"):
            ctx = task_context(self.store, self.task, "antigravity", conn_id=conn)
            t = Turn(self.store, self.task, "antigravity", "carbon", msg, ctx,
                     native="agy-s1", scope="oauth-personal")
            if finish_status:
                t.finish(finish_status)
            return t

        # 1. Cold start: full route with task_resume-first guidance and no-local-cache write rule.
        t1 = run_turn("第一轮冷启")
        self.assertIn("开发接力用本机 ledger_antigravity", t1.prompt)
        self.assertIn("优先用 task_resume 一次取当前版本、文件变化与摘要", t1.prompt)
        self.assertIn("不可将本地版本提示或缓存作为审批、验收或写依据", t1.prompt)

        # 2. Hot turn with no changes: 0 ledger-route bytes sent.
        t2 = run_turn("第二轮无变化")
        self.assertNotIn("ledger_antigravity", t2.prompt)
        self.assertNotIn("增量信号", t2.prompt)

        # 3. Hot turn with file modification + verified handoff write: compact delta only!
        (self.repo / "file.py").write_text("v = 2\n", encoding="utf8")
        payload_v1 = _verified_payload(topic, 1, worker, ["file.py"])
        payload_v1["receipt"]["skipped_sensitive"] = ["secrets.env"]
        note_write(
            key, "antigravity", "ledger_antigravity", "task_handoff",
            dict(task_id=topic, revision=0, summary=f"save {t1.ledger_ref}", files=["file.py"]),
            SimpleNamespace(isError=False, structuredContent=payload_v1),
        )
        t3 = run_turn("第三轮文件与版本变化")
        self.assertIn("增量信号：", t3.prompt)
        self.assertIn("最近确认写回版本 1", t3.prompt)
        self.assertIn("任务文件标记 ", t3.prompt)
        self.assertIn("1 个敏感路径受限或被跳过", t3.prompt)
        self.assertIn("写冲突先重读", t3.prompt)
        self.assertNotIn("开发接力用本机 ledger_antigravity", t3.prompt)

        # Verify raw sensitive filename never entered .ledger.sqlite3.
        raw_db = mcp_center.config_path(key).with_suffix(".ledger.sqlite3").read_bytes()
        self.assertNotIn(b"secrets.env", raw_db)

        # 4. Missed write in Turn 4 -> Turn 5 hot turn preserves full pending_handoff alert, then clears cleanly.
        t4 = Turn(self.store, self.task, "antigravity", "carbon", "第四轮改文件漏写",
                  task_context(self.store, self.task, "antigravity", conn_id="conn-1"),
                  native="agy-s1", scope="oauth-personal")
        (self.repo / "file.py").write_text("v = 3\n", encoding="utf8")
        t4.finish("completed")
        t5 = run_turn("第五轮热轮检查待补")
        self.assertIn("增量信号：", t5.prompt)
        self.assertIn("待补交接", t5.prompt)
        self.assertIn(t4.ledger_ref, t5.prompt)
        self.assertNotIn("开发接力用本机 ledger_antigravity", t5.prompt)

        clean_v2 = _verified_payload(topic, 2, worker, ["file.py"])
        clean_v2["receipt"]["skipped_sensitive"] = []
        note_write(
            key, "antigravity", "ledger_antigravity", "task_handoff",
            dict(task_id=topic, revision=1, summary=f"补写 {t4.ledger_ref}", files=["file.py"]),
            SimpleNamespace(isError=False, structuredContent=clean_v2),
        )
        t6 = run_turn("第六轮核销后")
        self.assertIn("待补交接已核销", t6.prompt)
        self.assertIn("敏感路径提醒已解除", t6.prompt)
        self.assertNotIn("开发接力用本机 ledger_antigravity", t6.prompt)

        # Quantify multi-turn overhead savings on the same task.
        stats = context_stats(self.store, self.task, "antigravity")
        self.assertEqual(stats["rounds"], 6)
        self.assertLess(stats["sent_bytes"] * 2, stats["reference_bytes"])

        # 5. ACP reconnect (new conn_id), MCP grant revision change, or ledger_mode change -> FULL prompt!
        t_reconn = run_turn("重连新连接身份", conn="conn-2")
        self.assertIn("开发接力用本机 ledger_antigravity", t_reconn.prompt)
        self.assertIn("首次接入或身份变更时先用 handoff_status 核对项目和身份", t_reconn.prompt)

        self.entries["ledger_antigravity"]["revision"] = "rev-regranted"
        t_regrant = run_turn("授权版本更新", conn="conn-2")
        self.assertIn("开发接力用本机 ledger_antigravity", t_regrant.prompt)

        self.entries["ledger_antigravity"]["ledger_mode"] = "shared"
        t_mode = run_turn("切换共享模式", conn="conn-2")
        self.assertIn("开发接力用本机 ledger_antigravity", t_mode.prompt)
        self.assertIn("共享连接安全模式", t_mode.prompt)


@unittest.skipUnless((REAL_INSTALLED_LEDGER / "isolated-r1" / "site").is_dir(), "Requires local handoff-ledger 0.4.0")
class RealLedgerRelayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._class_tmp = tempfile.TemporaryDirectory()
        cls.base_appdata = Path(cls._class_tmp.name).resolve()
        target_ledger = cls.base_appdata / "PersonalWorkbench" / "handoff-ledger" / "0.4.0-b16e79c"
        target_ledger.mkdir(parents=True)
        shutil.copy2(REAL_INSTALLED_LEDGER / "serve.py", target_ledger / "serve.py")
        site_dst = target_ledger / "isolated-r1" / "site"
        site_dst.parent.mkdir(parents=True)
        shutil.copytree(REAL_INSTALLED_LEDGER / "isolated-r1" / "site", site_dst)
        cls.launcher = target_ledger / "serve.py"

    @classmethod
    def tearDownClass(cls):
        cls._class_tmp.cleanup()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        case_dir = Path(tmp.name).resolve()
        self.appdata = self.base_appdata
        mcp_dir = self.appdata / "PersonalWorkbench" / "mcp-center"
        if mcp_dir.exists():
            shutil.rmtree(mcp_dir)

        self.repo = case_dir / "repo1"
        self.repo.mkdir()
        (self.repo / "app.py").write_text("v = 1\n", encoding="utf8")
        self.repo2 = case_dir / "repo2"
        self.repo2.mkdir()
        (self.repo2 / "app.py").write_text("v = 1\n", encoding="utf8")
        self.ledger_home = case_dir / "ledger-home"
        self.ledger_home.mkdir()

        self.env_patch = patch.dict(os.environ, {"LOCALAPPDATA": str(self.appdata)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.python_exe = str(Path(sys.executable).with_name("python.exe"))

    def _register(self, project, host):
        added = mcp_center.manage(project, dict(
            project=str(project), action="add", name="ledger_" + host, kind="stdio",
            command=self.python_exe,
            args=["-I", "-B", "-X", "utf8", str(self.launcher), "--project", str(project.resolve()),
                  "--home", str(self.ledger_home), "serve", "--agent", host, "--instance", "author"],
            env=[],
        ))
        rec = next(s for s in added["servers"] if s["name"] == "ledger_" + host)
        all_tools = [t["name"] for t in rec["tools"]]
        granted = mcp_center.manage(project, dict(
            project=str(project), action="grant", name="ledger_" + host,
            revision=rec["revision"], enabled=True, hosts=[host], allowed=all_tools,
        ))
        return next(s for s in granted["servers"] if s["name"] == "ledger_" + host)

    @staticmethod
    def _decode(call_result):
        if getattr(call_result, "structuredContent", None) is not None:
            return call_result.structuredContent
        return json.loads(call_result.content[0].text)

    def _with_client(self, spec, fn):
        async def runner():
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            params = StdioServerParameters(**spec, env={**os.environ, "LOCALAPPDATA": str(self.appdata)})
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as client:
                    await client.initialize()
                    return await fn(client)
        return asyncio.run(asyncio.wait_for(runner(), timeout=45))

    def test_shared_safe_mode_status_filters_and_two_worker_pending_isolation(self):
        rec = self._register(self.repo, "codex")
        store = V6Store(self.repo)
        task = store.ledger.exchange.enqueue("RealRelay", "Two workers", ["app.py"], ["Verify"])["id"]
        topic = task_topic(task)
        key = mcp_center.scope(self.repo)

        # 1. Default isolated connection: handoff_status reports isolated + connection scopes.
        default_spec = mcp_center.servers(self.repo, "codex")["ledger_codex"]

        async def check_default(client):
            st = self._decode(await client.call_tool("handoff_status", {}))
            self.assertEqual(st["connection_mode"], "isolated")
            self.assertEqual(st["private_scope"], "connection")
            self.assertEqual(st["context_scope"], "connection")
            res = await client.call_tool("private_note", {"title": "temp", "body": "ephemeral-secret"})
            self.assertFalse(res.isError)
        self._with_client(default_spec, check_default)

        # 2. Real stdio two-connection regression: Turn A edits app.py and misses write -> pending.
        #    Second independent connection worker-B saves app.py on same topic -> MUST NOT clear Turn A!
        t_a = Turn(store, task, "codex", "demo", "开发A", task_context(store, task, "codex"))
        (self.repo / "app.py").write_text("v = 2\n", encoding="utf8")
        t_a.bind("s-a")
        t_a.finish("completed")
        self.assertEqual(pending_handoff(key, topic, "codex")["ref"], t_a.ledger_ref)

        async def worker_b_uncorrelated_save(client):
            saved = await client.call_tool(
                "task_handoff",
                {"task_id": topic, "revision": 0, "summary": "worker-B independent save", "files": ["app.py"]},
            )
            self.assertFalse(saved.isError)
            self.assertEqual(self._decode(saved)["revision"], 1)
        self._with_client(default_spec, worker_b_uncorrelated_save)
        self.assertEqual(revision_hint(key, topic), 1)
        # Turn A's pending obligation MUST remain active!
        self.assertIsNotNone(pending_handoff(key, topic, "codex"))
        self.assertEqual(pending_handoff(key, topic, "codex")["ref"], t_a.ledger_ref)

        # Now correlated save carrying t_a.ledger_ref clears Turn A's obligation!
        async def correlated_save(client):
            saved = await client.call_tool(
                "task_handoff",
                {"task_id": topic, "revision": 1, "summary": f"补交 {t_a.ledger_ref}", "files": ["app.py"]},
            )
            self.assertFalse(saved.isError)
            self.assertEqual(self._decode(saved)["revision"], 2)
        self._with_client(default_spec, correlated_save)
        self.assertIsNone(pending_handoff(key, topic, "codex"))

        # 3. Grant with shared=True: handoff_status reports disabled scopes and direct calls are blocked.
        all_tools = [t["name"] for t in rec["tools"]]
        mcp_center.manage(self.repo, dict(
            project=str(self.repo), action="grant", name="ledger_codex",
            revision=rec["revision"], enabled=True, hosts=["codex"], allowed=all_tools, shared=True,
        ))
        shared_spec = mcp_center.servers(self.repo, "codex")["ledger_codex"]

        async def check_shared(client):
            listed = set(await mcp_center.tools(client))
            self.assertTrue(listed.issubset(SHARED_LEDGER_TOOLS))
            for forbidden, payload in (
                ("private_note", {"title": "x", "body": "y"}),
                ("private_recall", {"query": "x"}),
                ("context_capture", {"content": "raw text", "task_id": "t1"}),
                ("context_search", {"query": "raw", "task_id": "t1"}),
                ("context_expand", {"block_id": "b1", "task_id": "t1"}),
                ("context_compress", {"source_ids": ["b1"], "summary": "s", "task_id": "t1"}),
                ("context_status", {"task_id": "t1"}),
                ("memory_feed", {"reader_id": "r1"}),
                ("context_share", {"task_id": "t1", "read_id": "r1", "finding": "f"}),
            ):
                self.assertNotIn(forbidden, listed)
                denied = await client.call_tool(forbidden, payload)
                self.assertTrue(denied.isError, forbidden)

            status_data = self._decode(await client.call_tool("handoff_status", {}))
            self.assertTrue(status_data["instance"].startswith("shared-"))
            self.assertEqual(status_data["connection_mode"], "shared")
            self.assertEqual(status_data["private_scope"], "disabled")
            self.assertEqual(status_data["context_scope"], "disabled")
            self.assertEqual(status_data["archive_policy"], "disabled")
        self._with_client(shared_spec, check_shared)

        latest = next(s for s in mcp_center.manage(self.repo)["servers"] if s["name"] == "ledger_codex")
        disabled = mcp_center.manage(self.repo, dict(
            project=str(self.repo), action="grant", name="ledger_codex",
            revision=latest["revision"], enabled=False, hosts=[], allowed=[],
        ))
        self.assertFalse(disabled["servers"][0]["enabled"])

    def test_persistent_role_persists_only_notes_wipes_raw_archive_and_reports_scopes(self):
        sys.path.insert(0, str(self.launcher.parent / "isolated-r1" / "site"))
        from handoff_ledger_mcp.context_archive import ContextArchive
        shared_archive = ContextArchive(str(self.repo))
        seeded = shared_archive.capture("SHARED_RAW_ARCHIVE_SECRET", task_id="t-shared")

        rec_codex = self._register(self.repo, "codex")
        self._register(self.repo, "claude")
        self._register(self.repo2, "codex")

        with self.assertRaises(ValueError):
            mcp_center.manage(self.repo, dict(
                project=str(self.repo), action="grant", name="ledger_codex",
                revision=rec_codex["revision"], enabled=True, hosts=["codex"],
                allowed=[t["name"] for t in rec_codex["tools"]], role="author",
            ))

        writer_spec = mcp_center.servers(self.repo, "codex", role="writer")["ledger_codex"]
        captured_block = {}

        async def session_one(client):
            st = self._decode(await client.call_tool("handoff_status", {}))
            self.assertEqual(st["identity"], "codex:writer")
            self.assertEqual(st["instance"], "writer")
            self.assertEqual(st["connection_mode"], "role")
            self.assertEqual(st["private_scope"], "persistent")
            self.assertEqual(st["context_scope"], "connection")

            saved = await client.call_tool("private_note", {"title": "writer-note", "body": "PERSIST_WRITER_TOKEN"})
            self.assertFalse(saved.isError)

            # Cannot see shared project archive.
            arch_status = self._decode(await client.call_tool("context_status", {"task_id": "t-shared"}))
            self.assertEqual(arch_status["total_blocks"], 0)
            self.assertTrue((await client.call_tool(
                "context_expand", {"block_id": seeded["id"], "task_id": "t-shared"}
            )).isError)

            # Capture raw text in this role session's temporary archive; readable only within this live connection.
            cap = self._decode(await client.call_tool(
                "context_capture", {"content": "EPHEMERAL_ROLE_RAW_TEXT", "task_id": "t-role"}
            ))
            captured_block["id"] = cap["id"]
            in_conn = self._decode(await client.call_tool(
                "context_search", {"query": "EPHEMERAL_ROLE_RAW_TEXT", "task_id": "t-role"}
            ))
            rows = in_conn.get("result", in_conn) if isinstance(in_conn, dict) else in_conn
            self.assertEqual(len(rows), 1)
        self._with_client(writer_spec, session_one)

        # Reconnect same project + same host + role="writer":
        # Named private_note MUST persist, while raw context_archive text MUST be wiped!
        async def session_two(client):
            st = self._decode(await client.call_tool("handoff_status", {}))
            self.assertEqual(st["private_scope"], "persistent")
            self.assertEqual(st["context_scope"], "connection")

            found = self._decode(await client.call_tool("private_recall", {"query": "PERSIST_WRITER_TOKEN"}))
            self.assertEqual(len(found["entries"]), 1)

            after_status = self._decode(await client.call_tool("context_status", {"task_id": "t-role"}))
            self.assertEqual(after_status["total_blocks"], 0)
            after_search = self._decode(await client.call_tool(
                "context_search", {"query": "EPHEMERAL_ROLE_RAW_TEXT", "task_id": "t-role"}
            ))
            rows = after_search.get("result", after_search) if isinstance(after_search, dict) else after_search
            self.assertEqual(rows, [])
            after_expand = await client.call_tool(
                "context_expand", {"block_id": captured_block["id"], "task_id": "t-role"}
            )
            self.assertTrue(after_expand.isError)
        self._with_client(writer_spec, session_two)

        # Different role, different host, and different project cannot see writer's private note.
        for other_spec in (
            mcp_center.servers(self.repo, "codex", role="reviewer")["ledger_codex"],
            mcp_center.servers(self.repo, "claude", role="writer")["ledger_claude"],
            mcp_center.servers(self.repo2, "codex", role="writer")["ledger_codex"],
        ):
            async def check_isolated(client):
                found = self._decode(await client.call_tool("private_recall", {"query": "PERSIST_WRITER_TOKEN"}))
                self.assertEqual(found["entries"], [])
            self._with_client(other_spec, check_isolated)


if __name__ == "__main__":
    unittest.main()
