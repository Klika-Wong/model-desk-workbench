"""Crash and retry at the actual stage audit file boundary."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from stage_executors import load_context_audit, record_context_audit

IDS = ("goal-a", "stage-b", "dispatch.1")
OLD = {"block_ids": ["旧记录"], "char_budget": 300}
NEW = {"block_ids": ["新记录", "second"], "char_budget": 900}


def _write_halfway(root, ready, resume):
    original_open = Path.open

    @contextmanager
    def split_write(path, mode="r", *args, **kwargs):
        with original_open(path, mode, *args, **kwargs) as stream:
            if "stage-context-audit" in path.parts and mode in ("w", "x"):
                write = stream.write

                def interrupted(text):
                    mid = len(text) // 2
                    write(text[:mid])
                    stream.flush()
                    os.fsync(stream.fileno())
                    ready.set()
                    if not resume.wait(15):
                        raise TimeoutError("test writer was not released")
                    return mid + write(text[mid:])

                stream.write = interrupted
            yield stream

    with patch.object(Path, "open", split_write):
        record_context_audit(root, *IDS, NEW)


class StageAuditAtomicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def pause_writer(self):
        ctx = multiprocessing.get_context("spawn")
        ready, resume = ctx.Event(), ctx.Event()
        child = ctx.Process(target=_write_halfway, args=(self.root, ready, resume))
        child.start()
        def cleanup():
            if child.is_alive():
                child.terminate()
            child.join(5)
            child.close()
        self.addCleanup(cleanup)
        self.assertTrue(ready.wait(8), "writer did not reach the half-written file")
        return child, resume

    def test_crashed_overwrite_preserves_previous_bytes_and_retry(self):
        path = record_context_audit(self.root, *IDS, OLD)
        before = path.read_bytes()
        previous = load_context_audit(self.root, *IDS)
        child, _ = self.pause_writer()
        child.terminate()
        child.join(5)
        self.assertIsNotNone(child.exitcode)
        self.assertNotEqual(child.exitcode, 0)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(load_context_audit(self.root, *IDS), previous)
        self.assertEqual(record_context_audit(self.root, *IDS, NEW), path)
        self.assertEqual(load_context_audit(self.root, *IDS), {**previous, **NEW})
        self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_reader_sees_only_committed_audit_while_writer_is_alive(self):
        path = record_context_audit(self.root, *IDS, OLD)
        child, resume = self.pause_writer()
        self.assertEqual(load_context_audit(self.root, *IDS)["block_ids"], OLD["block_ids"])
        resume.set()
        child.join(5)
        self.assertEqual(child.exitcode, 0)
        self.assertEqual(load_context_audit(self.root, *IDS)["block_ids"], NEW["block_ids"])
        self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_later_dispatch_reclaims_only_the_abandoned_stage_file(self):
        path = record_context_audit(self.root, *IDS, OLD)
        unrelated = path.parent / "notes.tmp"
        unrelated.write_text("keep", encoding="utf-8")
        child, _ = self.pause_writer()
        child.terminate()
        child.join(5)
        other = (*IDS[:2], "dispatch.2")
        record_context_audit(self.root, *other, NEW)
        self.assertEqual(load_context_audit(self.root, *IDS)["block_ids"], OLD["block_ids"])
        self.assertEqual(load_context_audit(self.root, *other)["block_ids"], NEW["block_ids"])
        self.assertEqual(list(path.parent.glob("*.tmp")), [unrelated])

    def test_replace_error_keeps_previous_record_and_cleans_temporary(self):
        path = record_context_audit(self.root, *IDS, OLD)
        before = path.read_bytes()
        with patch("os.replace", side_effect=PermissionError("fixture")):
            with self.assertRaises(PermissionError):
                record_context_audit(self.root, *IDS, NEW)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_second_dispatch_cannot_reclaim_live_writers_pending_file(self):
        child, resume = self.pause_writer()
        other = (*IDS[:2], "dispatch.2")
        with ThreadPoolExecutor(1) as pool:
            second = pool.submit(record_context_audit, self.root, *other, OLD)
            try:
                with self.assertRaises(TimeoutError):
                    second.result(timeout=.2)
                self.assertIsNone(load_context_audit(self.root, *IDS))
            finally:
                resume.set()
            second.result(timeout=8)
        child.join(5)
        self.assertEqual(child.exitcode, 0)
        self.assertEqual(load_context_audit(self.root, *IDS)["block_ids"], NEW["block_ids"])
        self.assertEqual(load_context_audit(self.root, *other)["block_ids"], OLD["block_ids"])

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_temporarily_open_destination_can_be_replaced(self):
        path = record_context_audit(self.root, *IDS, OLD)
        attempted = threading.Event()
        replace = os.replace
        def observe(source, dest):
            try:
                return replace(source, dest)
            except PermissionError:
                attempted.set()
                raise
        with ThreadPoolExecutor(1) as pool:
            with path.open("rb") as reader, patch("os.replace", observe):
                pending = pool.submit(record_context_audit, self.root, *IDS, NEW)
                self.assertTrue(attempted.wait(3))
                self.assertEqual(json.load(reader)["block_ids"], OLD["block_ids"])
            self.assertEqual(pending.result(timeout=3), path)
        self.assertEqual(load_context_audit(self.root, *IDS)["block_ids"], NEW["block_ids"])

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_persistent_sharing_error_leaves_old_record_intact(self):
        path = record_context_audit(self.root, *IDS, OLD)
        before = path.read_bytes()
        with path.open("rb"), self.assertRaises(PermissionError):
            record_context_audit(self.root, *IDS, NEW)
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(path.parent.glob("*.tmp")))

    def test_interrupted_first_save_is_absent_and_next_attempt_can_publish(self):
        child, _ = self.pause_writer()
        child.terminate()
        child.join(5)
        self.assertIsNone(load_context_audit(self.root, *IDS))
        path = record_context_audit(self.root, *IDS, NEW)
        self.assertEqual(load_context_audit(self.root, *IDS)["block_ids"], NEW["block_ids"])
        self.assertFalse(list(path.parent.glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
