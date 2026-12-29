"""Independent stage-context writers and a fresh reader on a real project."""
from contextlib import ExitStack
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stage_executors import load_stage_context, normalize_context_spec, save_stage_context


def selection(digit):
    return {"task_id": "goal", "block_ids": [digit * 32], "char_budget": 512}


def write_stage(root, stage, spec, entered, done, pause_at=None, paused=None, release=None):
    serialize = json.dumps
    replace = os.replace

    def pause():
        paused.set()
        if not release.wait(12):
            raise TimeoutError("test writer was not released")

    def before_serialize(value, *args, **kwargs):
        if isinstance(value, dict) and "stages" in value:
            pause()
        return serialize(value, *args, **kwargs)

    def before_replace(source, target):
        if Path(target).name == "stage-context.json":
            if pause_at == "exit":
                os._exit(27)
            pause()
        return replace(source, target)

    with ExitStack() as stack:
        if pause_at == "serialize":
            stack.enter_context(patch.object(json, "dumps", before_serialize))
        elif pause_at in ("replace", "exit"):
            stack.enter_context(patch.object(os, "replace", before_replace))
        entered.set()
        save_stage_context(root, "goal", stage, spec)
        done.set()


def reopen(root, output):
    with output:
        output.send({stage: load_stage_context(root, "goal", stage) for stage in ("a", "b", "keep")})


class StageContextConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = multiprocessing.get_context("spawn")
        self.path = self.root / ".workbench" / "stage-context.json"
        self.path.parent.mkdir()
        # Preserve fields and unrelated selections from an existing project.
        self.path.write_text(json.dumps({"version": 1, "extra": "keep", "stages": {
            "goal/b": selection("1"), "goal/keep": selection("2")}}), encoding="utf-8")

    def join(self, proc, expected=0):
        proc.join(15)
        if proc.is_alive():
            proc.kill()
            proc.join(5)
            self.fail("test process did not exit")
        self.assertEqual(proc.exitcode, expected)

    def check_reopened(self, a, b):
        reader, sender = self.ctx.Pipe(duplex=False)
        with reader, sender:
            proc = self.ctx.Process(target=reopen, args=(self.root, sender))
            proc.start()
            self.join(proc)
            self.assertTrue(reader.poll(2))
            actual = reader.recv()
        expected = {"a": a, "b": b, "keep": selection("2")}
        self.assertEqual(actual, {key: normalize_context_spec(spec) for key, spec in expected.items()})
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((doc["version"], doc["extra"]), (1, "keep"))
        self.assertEqual(set(doc["stages"]), {"goal/" + key for key, value in expected.items() if value is not None})

    def overlap(self, first, second, pause_at="serialize"):
        paused, release, entered, done = (self.ctx.Event() for _ in range(4))
        # The spawn child may still be rebuilding these semaphores after start() returns.
        first_signals = self.ctx.Event(), self.ctx.Event()
        left = self.ctx.Process(target=write_stage, args=(self.root, *first, *first_signals, pause_at, paused, release))
        right = self.ctx.Process(target=write_stage, args=(self.root, *second, entered, done))
        left.start()
        try:
            self.assertTrue(paused.wait(8))
            right.start()
            self.assertTrue(entered.wait(8))
            done.wait(.6)
        finally:
            release.set()
            try:
                self.join(left)
            finally:
                if right.pid is not None:
                    self.join(right)

    def test_two_stages_saved(self):
        self.overlap(("a", selection("a")), ("b", selection("b")))
        self.check_reopened(selection("a"), selection("b"))

    def test_save_then_clear(self):
        self.overlap(("a", selection("a")), ("b", None))
        self.check_reopened(selection("a"), None)

    def test_clear_then_save(self):
        self.overlap(("b", None), ("a", selection("a")))
        self.check_reopened(selection("a"), None)

    def test_writer_paused_immediately_before_replace(self):
        self.overlap(("a", selection("a")), ("b", selection("b")), pause_at="replace")
        self.check_reopened(selection("a"), selection("b"))

    def test_failed_replace_preserves_previous_file_and_cleans_temp(self):
        original = self.path.read_bytes()
        with patch.object(os, "replace", side_effect=OSError("test replace failure")), \
                self.assertRaisesRegex(OSError, "test replace failure"):
            save_stage_context(self.root, "goal", "a", selection("a"))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])
        save_stage_context(self.root, "goal", "a", selection("a"))
        self.check_reopened(selection("a"), selection("1"))

    def test_process_exit_before_replace_releases_lock(self):
        original = self.path.read_bytes()
        signals = self.ctx.Event(), self.ctx.Event()
        proc = self.ctx.Process(target=write_stage, args=(self.root, "a", selection("a"), *signals, "exit"))
        proc.start()
        self.join(proc, expected=27)
        self.assertEqual(self.path.read_bytes(), original)
        save_stage_context(self.root, "goal", "b", selection("b"))
        self.check_reopened(None, selection("b"))


if __name__ == "__main__":
    unittest.main()
