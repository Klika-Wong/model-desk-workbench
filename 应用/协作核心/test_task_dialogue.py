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

    def test_conflicting_native_confirmation(self):
        first = self.turn("task", {}, native="expected")
        with self.assertRaises(ValueError):
            first.bind("different")

    def test_counters_use_native_total_at_dispatch(self):
        sid = "01a25aac-be00-7000-8000-000000000001"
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
