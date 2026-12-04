"""Offline tests for explicit stage context-archive continuation.

The archive lives in a temporary project. No model, network, Git write or real
executor is used: the OpenCode runner talks to a fake ``subprocess.Popen`` and
the prompt argv is inspected directly.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parent
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

from context_archive import ContextArchive  # noqa: E402
from stage_controller import StageController  # noqa: E402
import stage_executors  # noqa: E402


def summary_block(root: Path, text: str, *, task_id: str, session_id=None) -> dict:
    archive = ContextArchive(root)
    source = archive.capture(text, task_id=task_id, session_id=session_id)
    return archive.compress([source["id"]], "摘要：" + text,
                            task_id=task_id, session_id=session_id)


class StageArchivePromptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "project"
        self.root.mkdir()
        (self.root / "draft.md").write_text("上游产物内容", encoding="utf-8")
        self.handoff = StageController(self.root).compute_handoff(
            "goal-1", "s1", ["draft.md"])
        self.block = summary_block(self.root, "阶段一结论：采用方案乙。", task_id="goal-1")

    def _stage(self, block_ids, **extra):
        context = {"task_id": "goal-1", "block_ids": list(block_ids),
                   "char_budget": 2000}
        context.update(extra)
        return {
            "goal_id": "goal-1",
            "stage_id": "s2",
            "executor": "opencode",
            "model": "opencode-go/test-model",
            "effort": "medium",
            "prompt": "请继续实现",
            "context": context,
        }

    def test_prompt_contains_selected_summary_tier_and_handoff(self):
        prompt, audit = stage_executors.prepare_stage_prompt(
            self.root, self._stage([self.block["id"]]), self.handoff)

        self.assertIn("阶段一结论：采用方案乙。", prompt)
        self.assertIn(f"context_block_id={self.block['id']}", prompt)
        self.assertIn(f"tier={self.block['tier']}", prompt)
        self.assertIn(self.handoff["handoff_sha256"], prompt)
        self.assertIn("draft.md", prompt)
        self.assertNotIn(str(self.root), prompt)

        self.assertEqual(audit["block_ids"], [self.block["id"]])
        self.assertEqual(audit["task_id"], "goal-1")
        self.assertEqual(audit["handoff_sha256"], self.handoff["handoff_sha256"])
        self.assertEqual(audit["artifact_paths"], ["draft.md"])
        self.assertEqual(audit["blocks"][0]["tier"], self.block["tier"])
        self.assertFalse(audit["truncated"])

    def test_character_budget_truncates_and_omits_blocks(self):
        first = summary_block(self.root, "甲" * 400, task_id="goal-1")
        second = summary_block(self.root, "乙" * 400, task_id="goal-1")
        stage = self._stage([first["id"], second["id"]], char_budget=100)

        prompt, audit = stage_executors.prepare_stage_prompt(
            self.root, stage, self.handoff)

        self.assertIn(first["id"], prompt)
        self.assertNotIn(second["id"], prompt)
        self.assertIn("截断", prompt)
        self.assertTrue(audit["truncated"])
        self.assertEqual(audit["block_ids"], [first["id"]])
        self.assertEqual(audit["omitted_block_ids"], [second["id"]])
        self.assertEqual(audit["chars_used"], 100)
        self.assertEqual(audit["char_budget"], 100)

    # ------------------------------------------------------------------ #
    # Isolation and refusal
    # ------------------------------------------------------------------ #
    def test_foreign_task_block_is_refused(self):
        foreign = summary_block(self.root, "另一个任务的结论", task_id="goal-other")
        stage = self._stage([foreign["id"]])

        with self.assertRaises(stage_executors.StageContextError) as raised:
            stage_executors.prepare_stage_prompt(self.root, stage, self.handoff)
        self.assertIn("作用域", str(raised.exception))

        with self.assertRaises(stage_executors.StageContextError):
            stage_executors.validate_stage_context(self.root, stage["context"])

    def test_missing_block_is_refused_not_reported_as_complete(self):
        stage = self._stage(["a" * 32])
        with self.assertRaises(stage_executors.StageContextError) as raised:
            stage_executors.validate_stage_context(self.root, stage["context"])
        self.assertIn("不可用", str(raised.exception))

    def test_block_from_another_project_is_refused(self):
        other = Path(self.tmp.name).resolve() / "other"
        other.mkdir()
        foreign = summary_block(other, "外部项目摘要", task_id="goal-1")
        stage = self._stage([foreign["id"]])

        with self.assertRaises(stage_executors.StageContextError):
            stage_executors.prepare_stage_prompt(self.root, stage, self.handoff)

    def test_invalid_selection_shape_is_rejected(self):
        cases = [
            {"task_id": "goal-1", "block_ids": []},
            {"task_id": "goal-1", "block_ids": ["short"]},
            {"task_id": "goal-1", "block_ids": [self.block["id"], self.block["id"]]},
            {"task_id": "goal-1", "block_ids": [self.block["id"]], "char_budget": 5},
            {"task_id": "goal-1", "block_ids": [self.block["id"]], "unknown": 1},
            {"block_ids": [self.block["id"]]},
        ]
        for spec in cases:
            with self.subTest(spec=spec), self.assertRaises(stage_executors.StageContextError):
                stage_executors.normalize_context_spec(spec)

    def test_prompt_without_explicit_selection_is_unchanged(self):
        stage = self._stage([self.block["id"]])
        stage.pop("context")
        prompt, audit = stage_executors.prepare_stage_prompt(
            self.root, stage, self.handoff)
        self.assertIsNone(audit)
        self.assertEqual(prompt, "请继续实现" + stage_executors._handoff_prompt(self.handoff))

    # ------------------------------------------------------------------ #
    # Actual prompt handed to the (fake) executor
    # ------------------------------------------------------------------ #
    def test_fake_opencode_process_receives_archive_and_handoff_prompt(self):
        recorded = {}

        class FakeProcess:
            def __init__(self, args, **kwargs):
                recorded["args"] = list(args)
                self.stdout = io.StringIO(
                    '{"type":"text","part":{"text":"done"}}\n')
                self.returncode = 0

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        with patch.object(stage_executors, "resolve_opencode_cli",
                          return_value="fake-opencode"), \
                patch.object(stage_executors.subprocess, "Popen",
                             side_effect=FakeProcess):
            result = stage_executors.run_opencode_stage(
                self.root, self._stage([self.block["id"]]), self.handoff,
                timeout=30)

        self.assertTrue(result["ok"])
        prompt = recorded["args"][-1]
        self.assertIn("阶段一结论：采用方案乙。", prompt)
        self.assertIn(f"context_block_id={self.block['id']}", prompt)
        self.assertIn(self.handoff["handoff_sha256"], prompt)
        self.assertIn("draft.md", prompt)
        self.assertEqual(result["context_audit"]["block_ids"], [self.block["id"]])
        self.assertIn("context_block_id", "".join(recorded["args"]))

    # ------------------------------------------------------------------ #
    # Persistence and source audit
    # ------------------------------------------------------------------ #
    def test_stage_selection_and_audit_are_queryable(self):
        spec = {"task_id": "goal-1", "block_ids": [self.block["id"]],
                "char_budget": 500}
        stage_executors.save_stage_context(self.root, "goal-1", "s2", spec)
        loaded = stage_executors.load_stage_context(self.root, "goal-1", "s2")
        self.assertEqual(loaded["task_id"], "goal-1")
        self.assertEqual(loaded["block_ids"], [self.block["id"]])
        self.assertEqual(loaded["char_budget"], 500)
        self.assertIsNone(stage_executors.load_stage_context(self.root, "goal-1", "s1"))

        _, audit = stage_executors.prepare_stage_prompt(
            self.root, self._stage([self.block["id"]], char_budget=500), self.handoff)
        path = stage_executors.record_context_audit(
            self.root, "goal-1", "s2", "dispatch-abc", audit)
        self.assertTrue(path.is_file())
        stored = stage_executors.load_context_audit(
            self.root, "goal-1", "s2", "dispatch-abc")
        self.assertEqual(stored["block_ids"], [self.block["id"]])
        self.assertEqual(stored["handoff_sha256"], self.handoff["handoff_sha256"])
        self.assertEqual(stored["dispatch_id"], "dispatch-abc")

        with self.assertRaises(stage_executors.StageContextError):
            stage_executors.record_context_audit(
                self.root, "goal-1", "s2", "../escape", audit)
        self.assertIsNone(stage_executors.load_context_audit(
            self.root, "goal-1", "s2", "../escape"))

    def test_clearing_selection_removes_persistence(self):
        spec = {"task_id": "goal-1", "block_ids": [self.block["id"]]}
        stage_executors.save_stage_context(self.root, "goal-1", "s2", spec)
        stage_executors.save_stage_context(self.root, "goal-1", "s2", None)
        self.assertIsNone(stage_executors.load_stage_context(self.root, "goal-1", "s2"))
        data = json.loads((self.root / ".workbench" / "stage-context.json")
                          .read_text(encoding="utf-8"))
        self.assertEqual(data["stages"], {})


if __name__ == "__main__":
    unittest.main()
