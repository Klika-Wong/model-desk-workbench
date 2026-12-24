import json
from pathlib import Path
import tempfile
import unittest

from task_dialogue import Turn
from v6_runner import codex_turn_usage, codex_usage_before_resume
from v6_store import V6Store


class TaskDialogueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = V6Store(self.root)

    def turn(self, task, blocks, **kwargs):
        return Turn(self.store, task, "codex", "model", "continue", blocks, **kwargs)

    def test_reopened_store_sends_changed_and_removed_only(self):
        first = self.turn("task", {"rules": "keep", "goal": "old", "file": "gone"})
        first.bind("native")
        first.finish("completed")
        self.store = V6Store(self.root)
        next_turn = self.turn("task", {"rules": "keep", "goal": "new"})
        self.assertEqual(next_turn.native, "native")
        self.assertEqual(next_turn.delta, {"goal":"new"})
        self.assertEqual(next_turn.removed, ["file"])
        next_turn.finish("completed")
        self.assertEqual(self.turn("task", {"rules":"keep","goal":"new"}).prompt,"continue")

    def test_no_duplicate_or_cross_project_task_role_reuse(self):
        initial = self.turn("task", {})
        with self.assertRaises(ValueError):
            self.turn("task", {})
        initial.bind("native")
        initial.finish("unknown")
        with self.assertRaises(ValueError):
            self.turn("task", {})
        self.assertFalse(self.turn("task", {}, role="review").native)
        self.assertFalse(self.turn("other task", {}).native)
        other = self.root / "other"
        other.mkdir()
        self.store = V6Store(other)
        self.assertFalse(self.turn("task", {}).native)

    def test_gemini_history_keeps_requested_and_verified_model_after_restart(self):
        import threading
        from unittest.mock import patch
        from task_dialogue import native_chat, rows
        from v6_runner import StreamingExecutor
        store = V6Store(self.root, hosts_override={"gemini": True})
        store.upsert_model(dict(host="gemini", model="fixture", enabled=True))
        (self.root / "proof.txt").write_text("fixture", encoding="utf8")
        task = store.ledger.exchange.enqueue("test", "fixture goal", ["proof.txt"], ["check"])["id"]
        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            kwargs["on_native_session"]("fixture-session")
            emit("stdout", "ok")
            return dict(ok=True, usage={"input_tokens": 7}, actual_model="observed", model_source=source)
        with patch.object(StreamingExecutor, "__call__", side_effect=execute), \
                patch("harness_keys.session_scope", return_value=""):
            for source in ("native_session", "request_only"):
                native_chat(store, dict(host="gemini", task_id=task, text="test", model="fixture"), threading.Event())
        first, second = rows(V6Store(self.root), task, "gemini")
        self.assertEqual(first["model"], "fixture")
        self.assertEqual(first.get("actual_model"), "observed")
        self.assertEqual(first["model_source"], "native_session")
        self.assertEqual(first["usage"], {"input_tokens": 7})
        self.assertEqual(second["model"], "fixture")
        self.assertEqual(second.get("actual_model"), "")
        self.assertEqual(second["model_source"], "request_only")

    def test_conflicting_native_confirmation(self):
        first = self.turn("task", {}, native="expected")
        with self.assertRaises(ValueError):
            first.bind("different")

    def test_counters_use_native_total_at_dispatch(self):
        sid = "01a25930-0ff0-75d0-b3d7-c5b7401bbfc6"
        self.assertEqual(codex_usage_before_resume(sid, self.root), {})
        log = self.root / "sessions/2026/12/09" / ("rollout-"+sid+".jsonl")
        log.parent.mkdir(parents=True)
        with log.open("w",encoding="utf-8") as f:
            for count in (12,34):
                event = {"type":"event_msg", "payload":{"type":"token_count","info":{"total_token_usage":{"input_tokens":count}}}}
                f.write(json.dumps(event)+"\n")
        before = codex_usage_before_resume(sid, self.root)
        self.assertEqual(codex_turn_usage({"input_tokens":72,"output_tokens":9},before),
                         {"input_tokens":38,"output_tokens":None})
        self.assertIsNone(codex_turn_usage({"input_tokens":2},before)["input_tokens"])

    def test_quantified_repeat_turn_overhead_across_reopened_store(self):
        from context_policy import context_stats
        from ledger_signals import note_write, task_topic
        from types import SimpleNamespace
        from unittest.mock import patch
        import mcp_center
        import sys

        src = self.root / "module.py"
        src.write_text("x = 1\n", encoding="utf8")
        task = self.store.ledger.exchange.enqueue("Overhead", "Measure repeat turns", ["module.py"], ["Verify"])["id"]
        launcher = self.root / "handoff-ledger" / "0.4.0-b16e79c" / "serve.py"
        launcher.parent.mkdir(parents=True)
        launcher.touch()
        names = ["task_handoff", "task_resume", "handoff_status"]
        entries = {
            "ledger_codex": dict(
                name="ledger_codex", enabled=True, hosts=["codex"], allowed=names, revision="r1",
                tools=[dict(name=n, readOnly=False) for n in names], kind="stdio",
                command=str(Path(sys.executable).with_name("python.exe")),
                args=["-I", "-B", "-X", "utf8", str(launcher), "--project", str(self.root.resolve()),
                      "--home", str(self.root.resolve()), "serve", "--agent", "codex", "--instance", "author"],
            )
        }
        from task_dialogue import task_context
        with patch("mcp_center.settings_dir", return_value=self.root.resolve()), \
                patch("mcp_center.load", return_value=entries):
            key = mcp_center.scope(self.root)
            mcp_center.config_path(key).parent.mkdir(parents=True, exist_ok=True)
            topic = task_topic(task)

            c1 = Turn(self.store, task, "codex", "model", "turn-1", task_context(self.store, task, "codex"))
            c1.bind("native-1")
            c1.finish("completed")

            # Reopen store to verify durable ledger_base metrics persistence across process restarts.
            self.store = V6Store(self.root)
            c2 = Turn(self.store, task, "codex", "model", "turn-2", task_context(self.store, task, "codex"))
            c2.finish("completed")
            self.assertEqual(c2.prompt, f"turn-2\n[交接关联编号: {c2.ledger_ref}]")

            src.write_text("x = 2\n", encoding="utf8")
            note_write(
                key, "codex", "ledger_codex", "task_handoff",
                dict(task_id=topic, revision=0, summary=f"ok {c2.ledger_ref}", files=["module.py"]),
                SimpleNamespace(isError=False, structuredContent=dict(
                    task_id=topic, revision=1, author="codex:worker-" + "b" * 32,
                    receipt=dict(ok=True, verified=True, unchanged=["module.py"], changed=[], missing=[]),
                )),
            )
            c3 = Turn(self.store, task, "codex", "model", "turn-3", task_context(self.store, task, "codex"))
            c3.finish("completed")
            self.assertIn("增量信号：", c3.prompt)
            self.assertNotIn("开发接力用本机 ledger_codex", c3.prompt)

            stats = context_stats(self.store, task, "codex")
            self.assertEqual(stats["rounds"], 3)
            # Cold turn ~1.3KB; 3 turns un-reused reference >3.9KB, actual sent <1.9KB (>50% total reduction).
            self.assertGreater(stats["reference_bytes"], 3000)
            self.assertLess(stats["sent_bytes"] * 2, stats["reference_bytes"])



class AdditionalHarnessTests(unittest.TestCase):
    def test_opencode_requires_exact_existing_project(self):
        from opencode_observer import require_session
        project=Path.cwd()
        sid="ses_case"
        require_session(project,sid,lambda path,cwd:{"data":{"id":sid,"location":{"directory":str(project)}}})
        for item in ({},{"id":"ses_other","location":{"directory":str(project)}},{"id":sid,"location":{"directory":str(project.parent)}}):
            with self.assertRaises(ValueError):
                require_session(project,sid,lambda path,cwd:{"data":item})

    def test_workbuddy_measures_only_current_native_messages(self):
        from native_workbuddy_dialogue import transcript_usage
        with tempfile.TemporaryDirectory() as directory:
            profile=Path(directory);project=profile.resolve()
            log=profile/"projects"/"this-project"/"sample.jsonl"
            log.parent.mkdir(parents=True)
            def row(role,ident,**fields):
                return json.dumps(dict(type="message",role=role,id=ident,sessionId="sample",cwd=str(project),**fields))+"\n"
            old=row("user","old",content=[dict(type="input_text",text="earlier")])
            counters=dict(input_tokens=12,output_tokens=5,cache_read_input_tokens=0,cache_creation_input_tokens=17)
            new=row("user","u1",content=[dict(type="input_text",text="new")])+row("assistant","a1",parentId="u1",message={"usage":counters})
            log.write_bytes((old+new).encode())
            self.assertEqual(transcript_usage(profile,project,"sample",len(old.encode()),"new"),
                             dict(input_tokens=12,output_tokens=5,cache_read_tokens=0,cache_write_tokens=17))
            self.assertEqual(transcript_usage(profile,project,"sample",0,"missing"),{})
            self.assertEqual(transcript_usage(profile,project.parent,"sample",0,"new"),{})
