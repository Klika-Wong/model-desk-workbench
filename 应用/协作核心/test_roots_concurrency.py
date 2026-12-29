import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import worktree_runner as registry


def mutate(root, op, entered, finished, prepared=None, release=None, crash=False):
    import os
    save = registry._save_roots

    def paused_save(*args):
        if prepared is not None:
            prepared.set()
            if crash:
                os._exit(31)
            if not release.wait(12):
                raise TimeoutError("fixture writer was not released")
        return save(*args)

    with patch.object(registry, "_save_roots", paused_save):
        entered.set()
        if op == "import":
            from v6_store import V6Store
            from workspace_hub import import_desktop_projects
            import_desktop_projects(V6Store(root))
        elif op == "remove":
            registry.remove_workspace_root(root, root / "old")
        else:
            registry.add_workspace_root(root, root / op)
        finished.set()


class ConcurrentRootsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("old", "A", "B", "desktop"):
            (self.root / name).mkdir()
        registry.add_workspace_root(self.root, self.root / "old")
        (self.root / "desktop/workspace.json").write_text(json.dumps(
            {"projects": [{"path": str(self.root / "B"), "name": "Imported B"}]}))
        self.ctx = multiprocessing.get_context("spawn")

    def paths(self):
        return {Path(row["path"]).name for row in registry.load_workspace_roots(self.root)}

    def overlap(self, first, second):
        entered, done, prepared, release = [self.ctx.Event() for _ in range(4)]
        # spawn drops Process._args at start. Keep the first writer's semaphores alive through join.
        first_signals = self.ctx.Event(), self.ctx.Event()
        p1 = self.ctx.Process(target=mutate, args=(self.root, first, *first_signals, prepared, release))
        p2 = self.ctx.Process(target=mutate, args=(self.root, second, entered, done))
        p1.start()
        try:
            self.assertTrue(prepared.wait(10))
            p2.start()
            self.assertTrue(entered.wait(10))
            done.wait(1)
        finally:
            release.set()
            for proc in (p1, p2):
                if proc.pid is not None:
                    proc.join(15)
                    if proc.is_alive():
                        proc.kill()
                        proc.join()
        self.assertEqual((p1.exitcode, p2.exitcode), (0, 0))

    def test_two_additions(self):
        self.overlap("A", "B")
        self.assertEqual(self.paths(), {self.root.name, "old", "A", "B"})

    def test_remove_overlaps_desktop_import(self):
        self.overlap("remove", "import")
        self.assertEqual(self.paths(), {self.root.name, "B"})

    def test_exit_before_replace_releases_writer(self):
        prepared = self.ctx.Event()
        signals = self.ctx.Event(), self.ctx.Event()
        proc = self.ctx.Process(target=mutate, args=(self.root, "A", *signals, prepared, None, True))
        proc.start()
        proc.join(12)
        self.assertEqual(proc.exitcode, 31)
        registry.add_workspace_root(self.root, self.root / "B")
        self.assertEqual(self.paths(), {self.root.name, "old", "B"})


if __name__ == "__main__":
    unittest.main()
