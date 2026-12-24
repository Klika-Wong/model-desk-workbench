"""D02 historical display and project switch checks with fictional data only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import threading
import unittest
from unittest.mock import patch

import test_v6_backend as fixtures
from v6_server import TaskProjectConflict
from v6_store import digest


class HistoryAndMemory(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.V6BackendTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_plain_file_preview_bounds_the_disk_read(self):
        from io import BytesIO
        from pathlib import Path
        manager = self.fixture.manager()
        rid = manager.create(dict(stages=[fixtures.stage()], auto_start=False, isolate_worktree=False))["run_id"]
        target = self.fixture.root / "large.txt"
        target.touch()
        original = Path.open
        reads = []

        class Preview(BytesIO):
            def read(self, size=-1):
                reads.append(size)
                return super().read(size)

        def opened(path, *args, **kwargs):
            if path == target:
                return Preview(b"x" * 2_000_001)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", opened):
            self.assertEqual(len(manager.diff(rid, target.name)["content"]), 2_000_000)
        self.assertEqual(reads, [2_000_000])

    def test_closed_history_preserves_eof_markers_counts_and_chinese_paths(self):
        self.fixture.init_git()
        a, b, binary = "中文甲.txt", "中文乙.txt", "图样.bin"
        root = self.fixture.root
        (root / a).write_bytes(b"old final")
        (root / b).write_bytes(b"-- old heading\n")
        (root / binary).write_bytes(b"\0old")
        self.fixture.git("add", "--", a, b, binary)
        self.fixture.git("commit", "-m", "fictional history fixture")

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            (cwd / a).write_bytes(b"new final")
            (cwd / b).write_bytes(b"++ new heading\n")
            (cwd / binary).write_bytes(b"\0new")
            return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)

        manager = self.fixture.manager(execute)
        rid = manager.create(dict(stages=[fixtures.stage()], isolate_worktree=True))["run_id"]
        manager.wait(rid)
        manager.verdict(rid, "s1", dict(action="reject", discard_worktree=True))
        (root / a).write_bytes(b"main checkout, not the archived worktree")
        full = manager.diff(rid)
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    self.fixture.store.mutate_run(rid, lambda r: r["evidence"].pop("patch_ranges", None))
                first = manager.diff(rid, a)
                second = manager.diff(rid, b)
                asset = manager.diff(rid, binary)
                self.assertIn("-old final\n\\ No newline at end of file\n"
                              "+new final\n\\ No newline at end of file\n", first["diff"])
                self.assertNotIn(b, first["diff"])
                self.assertNotIn("main checkout", first["diff"])
                self.assertEqual(first["content"], "")
                self.assertIn("--- old heading\n+++ new heading\n", second["diff"])
                self.assertNotIn("old final", second["diff"])
                self.assertEqual(asset["diff"], f"Binary files a/{binary} and b/{binary} differ\n")
                self.assertTrue(all(item["diff"] in full["diff"] for item in (first, second, asset)))
                files = {item["path"]: item for item in full["files"]}
                for path in (a, b):
                    self.assertEqual((files[path]["additions"], files[path]["deletions"]), (1, 1))
                self.assertEqual(files[binary]["sha256"], hashlib.sha256(b"\0new").hexdigest())

    def test_legacy_submitted_receipt_reopens_only_with_exact_artifact_bytes(self):
        self.fixture.init_git()
        root = self.fixture.root
        (root / "proof.txt").write_bytes(b"old")
        self.fixture.git("add", "proof.txt")
        self.fixture.git("commit", "-m", "old evidence fixture")

        def execute(selection, cwd, prompt, emit, cancel, **kwargs):
            (cwd / "proof.txt").write_bytes(b"new")
            return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kwargs)

        manager = self.fixture.manager(execute)
        rid = manager.create(dict(stages=[fixtures.stage(expected_artifacts=["proof.txt"])],
                                  isolate_worktree=False))["run_id"]
        manager.wait(rid)
        prior = digest(dict(files=[dict(path="proof.txt", status="M", additions=0, deletions=1,
                                        sha256=hashlib.sha256(b"new").hexdigest())],
                            diff="--- a/proof.txt\n+++ b/proof.txt\n@@ -1 +1 @@\n-old+new"))
        self.fixture.store.mutate_run(rid, lambda r: r["stages"][0].update(handoff_sha256=prior))
        manager.cancel(rid)
        recovery = dict(action="submit", expected_attempt=1, notes="核对历史模拟产物")
        proof = root / "proof.txt"
        proof.write_bytes(b"replacement")
        with self.assertRaisesRegex(ValueError, "哈希不一致"):
            manager.recover(rid, "s1", recovery)
        proof.write_bytes(b"new")
        reopened = manager.recover(rid, "s1", recovery)
        self.assertEqual(reopened["stages"][0]["state"], "submitted")
        self.assertNotIn("legacy_handoff_sha256", reopened["evidence"])
        self.assertNotEqual(reopened["stages"][0]["handoff_sha256"], prior)
        self.assertEqual(manager.verdict(rid, "s1", {"action": "accept"})["state"], "accepted")

    def test_incomplete_legacy_cache_does_not_show_combined_diff_for_one_file(self):
        from v6_runner import RunManager
        old = dict(files=[dict(path="甲.txt"), dict(path="乙.txt")],
                   diff="--- a/甲.txt\n+++ b/甲.txt\n@@ -1 +1 @@\n-old+new\n")
        self.assertEqual(RunManager._historical_patch(old, "甲.txt"), "")
        self.assertEqual(RunManager._historical_patch(old, "乙.txt"), "")
        self.assertEqual(RunManager._historical_patch(old, ""), old["diff"])

    def test_project_switch_after_context_capture_blocks_delayed_mutation(self):
        client, app = self.fixture.client()
        service = app.state.service
        a = self.fixture.root
        b = a.parent / "fictional-second"
        b.mkdir()
        # Importing the same content in two projects yields the same candidate ID.
        for project in (a, b):
            (project / "AGENTS.md").write_text("# Fictional\n\nUse sample inputs only.\n", encoding="utf-8")
        event, resume = threading.Event(), threading.Event()
        with client:
            def post(route, **data):
                return client.post("/api/v6/" + route, json=data)

            self.assertEqual(post("memory/import-agents", project=str(a), paths=["AGENTS.md"]).status_code, 200)
            first = client.get("/api/v6/memory?stage=candidate").json()["entries"][0]["id"]
            original_context = service.bound_context
            def paused_context(expected):
                captured = original_context(expected)
                if threading.current_thread().name.startswith("d02-delay"):
                    event.set()
                    if not resume.wait(10):
                        raise TimeoutError("switch fixture stalled")
                return captured

            with patch.object(service, "bound_context", side_effect=paused_context), \
                    ThreadPoolExecutor(max_workers=1, thread_name_prefix="d02-delay") as background:
                delayed = background.submit(service.dispatch, "POST", "memory/mutate", {},
                                            dict(project=str(a), action="confirm", entry_id=first))
                try:
                    self.assertTrue(event.wait(10))
                    selected = post("projects/select", path=str(b))
                    self.assertEqual(selected.status_code, 200)
                    client.headers["X-WB-Project-Epoch"] = str(selected.json()["project_epoch"])
                    self.assertEqual(post("memory/import-agents", project=str(b), paths=["AGENTS.md"]).status_code, 200)
                    self.assertEqual(client.get("/api/v6/memory?stage=candidate").json()["entries"][0]["id"], first)
                finally:
                    resume.set()
                with self.assertRaises(TaskProjectConflict):
                    delayed.result(timeout=10)
            self.assertEqual(post("memory/mutate", action="confirm", entry_id=first).status_code, 409)
            for project in (a, b):
                flow = service.context(project)["store"].memory
                flow.rebuild_index()
                self.assertEqual(flow.get_entry(first)["stage"], "candidate")


if __name__ == "__main__":
    unittest.main(verbosity=2)
