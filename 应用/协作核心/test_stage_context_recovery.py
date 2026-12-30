"""Crash recovery of project-local stage context on actual reopen paths."""
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stage_executors import load_stage_context, normalize_context_spec, save_stage_context
from test_stage_context_concurrency import selection, write_stage


def open_project(root, entry):
    if entry == "service":
        from v6_server import WorkbenchService
        with patch("workspace_hub.import_desktop_projects"):
            WorkbenchService(root, hosts_override={})
    elif entry == "stages":
        from stage_controller import StageController
        StageController(root)
    else:
        load_stage_context(root, "goal", "b")


class StageContextRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = multiprocessing.get_context("spawn")
        self.writer_signals = []
        save_stage_context(self.root, "goal", "b", selection("1"))
        self.path = self.root / ".workbench" / "stage-context.json"
        self.original = self.path.read_bytes()

    def finish(self, process, code=0):
        process.join(12)
        if process.is_alive():
            process.kill()
            process.join()
            self.fail("child did not finish")
        self.assertEqual(process.exitcode, code)

    def writer(self, mode, paused=None, release=None):
        # Retain every writer's semaphores after this helper returns, including simulated crashes.
        signals = self.ctx.Event(), self.ctx.Event()
        self.writer_signals.append(signals)
        process = self.ctx.Process(target=write_stage, args=(self.root, "b", selection("2"),
                                   *signals, mode, paused, release))
        process.start()
        return process

    def crash(self):
        self.finish(self.writer("exit"), 27)
        temps = list(self.path.parent.glob("stage-context.*.tmp"))
        self.assertEqual(len(temps), 1)
        return temps[0]

    def reopen(self, entry):
        reader = self.ctx.Process(target=open_project, args=(self.root, entry))
        reader.start()
        self.finish(reader)

    def test_service_open_cleans_orphan_and_keeps_last_commit(self):
        orphan = self.crash()
        siblings = ["models." + "1" * 32 + ".tmp", "stage-context.notes.tmp", "stage-context.json.tmp"]
        for name in siblings:
            (self.path.parent / name).write_bytes(b"keep")
        self.reopen("service")
        self.assertFalse(orphan.exists())
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(load_stage_context(self.root, "goal", "b"), normalize_context_spec(selection("1")))
        for name in siblings:
            self.assertEqual((self.path.parent / name).read_bytes(), b"keep")

    def test_first_save_interrupted_before_file_exists(self):
        self.path.unlink()
        orphan = self.crash()
        self.reopen("stages")
        self.assertFalse(orphan.exists())
        self.assertFalse(self.path.exists())
        self.assertIsNone(load_stage_context(self.root, "goal", "b"))

    def test_select_previously_open_project_cleans_orphan(self):
        from v6_server import WorkbenchService
        with patch("workspace_hub.import_desktop_projects"), patch("project_setup.setup"):
            service = WorkbenchService(self.root, hosts_override={})
            other = self.root / "other-project"
            other.mkdir()
            service.dispatch("POST", "projects/select", {}, {"path": str(other)})
            orphan = self.crash()
            service.dispatch("POST", "projects/select", {}, {"path": str(self.root)})
            self.assertFalse(orphan.exists())
            self.assertEqual(self.path.read_bytes(), self.original)

    def test_busy_orphan_retried_on_next_read(self):
        orphan = self.crash()
        with patch.object(Path, "unlink", side_effect=PermissionError("temporary file in use")):
            self.assertEqual(load_stage_context(self.root, "goal", "b"), normalize_context_spec(selection("1")))
        self.assertTrue(orphan.exists())
        self.reopen("context")
        self.assertFalse(orphan.exists())

    def test_context_read_removes_orphan(self):
        orphan = self.crash()
        self.reopen("context")
        self.assertFalse(orphan.exists())
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_reopen_during_active_write_leaves_live_file(self):
        orphan = self.crash()
        paused, release = self.ctx.Event(), self.ctx.Event()
        writer = self.writer("replace", paused, release)
        try:
            self.assertTrue(paused.wait(8))
            self.assertFalse(orphan.exists())
            live, = self.path.parent.glob("stage-context.*.tmp")
            staged = live.read_bytes()
            self.reopen("service")
            self.reopen("context")
            self.assertEqual(live.read_bytes(), staged)
            self.assertEqual(self.path.read_bytes(), self.original)
        finally:
            release.set()
            self.finish(writer)
        self.assertFalse(live.exists())
        self.assertEqual(load_stage_context(self.root, "goal", "b"), normalize_context_spec(selection("2")))


if __name__ == "__main__":
    unittest.main()
