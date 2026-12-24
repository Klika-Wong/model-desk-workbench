"""Real Git + SQLite failure at the final acceptance transaction."""
import hashlib
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_v6_backend as fixtures
import worktree_runner
from v6_server import WorkbenchService
from v6_store import digest


class MergeReceiptTests(unittest.TestCase):
    def setUp(self):
        f = fixtures.V6BackendTests()
        f.setUp()
        self.addCleanup(f.tearDown)
        self.root, self.git = f.root, f.git
        f.init_git()
        self.calls = 0

        def executor(selection, cwd, prompt, emit, cancel, **kw):
            self.calls += 1
            (cwd / "proof.txt").write_bytes(b"implementation")
            (cwd / "extra.txt").write_bytes(b"extra evidence")
            return fixtures.fake_runner(selection, cwd, prompt, emit, cancel, **kw)

        self.service = WorkbenchService(self.root, runner_override=executor, hosts_override=fixtures.HOSTS)
        self.addCleanup(lambda: self.service.shutdown())
        self.store = self.service.context()["store"]
        manager = self.service.context()["runs"]
        run = manager.create({"stages": [fixtures.stage(expected_artifacts=["proof.txt"])]})
        self.rid = run["run_id"]
        self.run_before = manager.wait(self.rid)
        self.assertEqual(self.run_before["state"], "submitted")
        self.evidence = manager.diff(self.rid)
        self.request = dict(action="accept", merge_worktree=True, expected_project=str(self.root),
                            notes="original human decision", artifact_paths=["extra.txt"],
                            expected_snapshot=digest(self.evidence["files"]))

    def post(self, data=None):
        return self.service.dispatch("POST", f"runs/{self.rid}/stages/s1/verdict", {}, data or self.request)["run"]

    def fault(self):
        with self.store.connect(write=True) as db:
            db.execute("""CREATE TRIGGER fail_receipt BEFORE INSERT ON v6_stages
                          WHEN NEW.state='accepted' BEGIN SELECT RAISE(ABORT,'fixture receipt failure'); END""")
        with self.assertRaises((sqlite3.DatabaseError, ValueError, RuntimeError)):
            self.post()
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("rev-list", "--count", "--merges", "HEAD"), "1")
        self.assertEqual((self.root / "proof.txt").read_bytes(), b"implementation")
        run = self.store.get_run(self.rid)
        self.assertEqual(run["state"], "submitted")
        self.assertFalse(run["stages"][0].get("acceptance_receipt"))
        self.original_receipt = run["pending_acceptance"]["receipt"]
        return head

    def enable_writes(self):
        with self.store.connect(write=True) as db:
            db.execute("DROP TRIGGER fail_receipt")

    def restart(self):
        self.service.shutdown()
        self.service = WorkbenchService(self.root, runner_override=lambda *a, **kw: self.fail("unexpected dispatch"),
                                        hosts_override=fixtures.HOSTS)
        self.store = self.service.context()["store"]

    def check(self, run, merge):
        self.assertEqual(run["state"], "accepted")
        self.assertTrue(run["worktree_closed"])
        stage = run["stages"][0]
        self.assertEqual(stage["state"], "accepted")
        self.assertEqual(stage["verdict_notes"], "original human decision")
        receipt = stage["acceptance_receipt"]
        self.assertEqual(receipt["call_id"], self.run_before["stages"][0]["call_id"])
        if hasattr(self, "original_receipt"):
            self.assertEqual(receipt, self.original_receipt)
        self.assertEqual(stage["accepted_evidence_sha256"], digest(self.evidence))
        self.assertEqual(receipt["snapshot"], self.request["expected_snapshot"])
        self.assertEqual(receipt["artifacts"]["extra.txt"], hashlib.sha256(b"extra evidence").hexdigest())
        self.assertEqual(receipt["merged_commit"], self.git("rev-parse", merge+"^2"))
        self.assertEqual(receipt["merge_commit"], merge)
        self.assertEqual(run["evidence"], self.evidence)
        self.assertEqual(self.git("rev-list", "--count", "--merges", merge), "1")
        self.assertEqual(self.calls, 1)
        self.assertFalse(Path(self.run_before["worktree_path"]).exists())

    def test_retry_keeps_original_receipt_without_remerging(self):
        head = self.fault()
        self.enable_writes()
        with patch.object(worktree_runner, "merge_task_branch", side_effect=AssertionError("second merge")):
            run = self.post(dict(self.request, notes="later retry", artifact_paths=[]))
            self.check(run, head)
            self.assertEqual(self.post()["stages"][0]["acceptance_receipt"], run["stages"][0]["acceptance_receipt"])
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def move_checkout_offline(self, path):
        self.assertTrue(path.resolve().is_relative_to(self.root))
        moved = self.root / ("offline-" + path.name)
        self.assertEqual(moved.resolve().parent, self.root)
        path.rename(moved)
        return moved

    def test_cleanup_after_merge_removes_only_target_stale_registration(self):
        a = Path(self.run_before["worktree_path"])
        b = Path(worktree_runner.create_task_worktree(self.root, "B")["path"])
        self.git("worktree", "lock", str(a))
        accepted = self.post()
        self.assertTrue(accepted["cleanup_pending"])
        receipt = accepted["stages"][0]["acceptance_receipt"]
        self.git("worktree", "unlock", str(a))
        moved_a = self.move_checkout_offline(a)
        moved_b = self.move_checkout_offline(b)
        manager = self.service.context()["runs"]
        for _ in range(2):
            run = manager.cleanup(self.rid)
            self.assertFalse(run["cleanup_pending"])
            self.assertTrue(run["worktree_closed"])
            self.assertEqual(run["stages"][0]["acceptance_receipt"], receipt)
        self.assertEqual(self.git("rev-parse", "HEAD"), receipt["merge_commit"])
        self.assertEqual((moved_a / "proof.txt").read_bytes(), b"implementation")
        self.assertTrue((moved_b / ".git").is_file())
        self.assertIn("branch refs/heads/wb-task/B", self.git("worktree", "list", "--porcelain"))
        self.assertTrue(self.git("branch", "--list", "wb-task/B"))

    def test_only_explicit_reject_and_discard_can_close_missing_checkout(self):
        moved = self.move_checkout_offline(Path(self.run_before["worktree_path"]))
        with self.assertRaisesRegex(ValueError, "隔离工作区不存在，请先恢复原目录"):
            self.post()
        with self.assertRaisesRegex(ValueError, "隔离工作区不存在，请先恢复原目录"):
            self.post(dict(action="reject", notes="keep checkout"))
        run = self.post(dict(action="reject", discard_worktree=True, notes="discard checkout"))
        self.assertEqual(run["state"], "rejected")
        self.assertTrue(run["worktree_closed"])
        self.assertEqual(run["evidence"], self.evidence)
        self.assertFalse(self.git("branch", "--list", "wb-task/" + self.rid))
        self.assertEqual((moved / "proof.txt").read_bytes(), b"implementation")

    def test_retry_with_default_unchecked_merge_returns_original_receipt(self):
        head = self.fault()
        self.enable_writes()
        retry = dict(self.request, merge_worktree=False, notes="")
        with patch.object(worktree_runner, "merge_task_branch", side_effect=AssertionError("second merge")):
            self.check(self.post(retry), head)
            self.check(self.post(retry), head)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_restart_recovers_on_original_branch_after_checkout_changes(self):
        head = self.fault()
        self.enable_writes()
        self.git("commit", "--allow-empty", "-qm", "later unrelated commit")
        self.git("checkout", "-qb", "other", head+"^1")
        unrelated = self.git("rev-parse", "HEAD")
        with patch.object(worktree_runner, "merge_task_branch", side_effect=AssertionError("second merge")):
            self.restart()
            self.check(self.store.get_run(self.rid), head)
            self.restart()
            self.check(self.store.get_run(self.rid), head)
        self.assertEqual(self.git("rev-parse", "HEAD"), unrelated)


    def test_receipt_restored_in_new_service_process(self):
        head = self.fault()
        self.enable_writes()
        self.service.shutdown()
        # Boot the same local HTTP service used by the desktop in a fresh interpreter.
        worker = """
import json, sys, urllib.request
from pathlib import Path
from unittest.mock import patch
from v6_server import ServerHandle
with patch('worktree_runner.merge_task_branch', side_effect=AssertionError('second merge')):
    server = ServerHandle(Path(sys.argv[1]), hosts_override={}).start()
    try:
        request = urllib.request.Request(f'http://127.0.0.1:{server.port}/api/v6/runs',
                                         headers={'X-WB-Nonce':server.auth_nonce})
        import time
        deadline = time.monotonic()+10
        while not server.server.started and time.monotonic()<deadline: time.sleep(.01)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=8) as response:
            run = next(r for r in json.load(response)['runs'] if r['run_id']==sys.argv[2])
        assert run['state']=='accepted' and run['worktree_closed']
    finally:
        server.stop()
"""
        result = subprocess.run([sys.executable, "-B", "-c", worker, str(self.root), self.rid],
                                cwd=Path(worktree_runner.__file__).parent, capture_output=True,
                                encoding="utf8", errors="replace", timeout=35)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.check(self.store.get_run(self.rid), head)

    def test_database_still_failing_leaves_intent_retryable(self):
        head = self.fault()
        self.restart()
        self.assertTrue(self.store.get_run(self.rid)["pending_acceptance"])
        with self.assertRaisesRegex(ValueError, "回执待写入"):
            self.post()
        with self.assertRaises(ValueError):
            self.service.context()["runs"].cancel(self.rid)
        self.enable_writes()
        self.check(self.post(), head)

    def test_failed_prepare_cannot_advance_target(self):
        head = self.git("rev-parse", "HEAD")
        with self.store.connect(write=True) as db:
            db.execute("""CREATE TRIGGER fail_prepare BEFORE UPDATE ON v6_runs
                      WHEN json_type(NEW.data,'$.pending_acceptance')='object'
                      BEGIN SELECT RAISE(ABORT,'fixture prepare failure'); END""")
        with self.assertRaisesRegex(ValueError, "本次未更新目标分支"):
            self.post()
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertFalse(self.store.get_run(self.rid).get("pending_acceptance"))
        with self.store.connect(write=True) as db:
            db.execute("DROP TRIGGER fail_prepare")
        run = self.post()
        self.check(run, self.git("rev-parse", "HEAD"))

    def test_interruption_before_publication_never_accepts_on_restart(self):
        head = self.git("rev-parse", "HEAD")
        original = worktree_runner._git
        def interrupt(repo, *args, **kwargs):
            if args[:2] == ("merge", "--ff-only"):
                raise OSError("fixture interruption before fast-forward")
            return original(repo, *args, **kwargs)
        with patch.object(worktree_runner, "_git", side_effect=interrupt), self.assertRaises(OSError):
            self.post()
        self.assertTrue(self.store.get_run(self.rid)["pending_acceptance"])
        self.restart()
        run = self.store.get_run(self.rid)
        self.assertEqual(run["state"], "submitted")
        self.assertFalse(run.get("pending_acceptance"))
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        run = self.post()
        self.check(run, self.git("rev-parse", "HEAD"))

    def test_rewind_to_original_base_preserves_evidence(self):
        head = self.fault()
        self.enable_writes()
        branch = self.git("branch", "--show-current")
        self.git("checkout", "-qb", "keep-merge", head)
        self.git("branch", "-f", branch, head+"^1")
        self.restart()
        self.assertEqual(self.store.get_run(self.rid)["state"], "submitted")
        with self.assertRaisesRegex(ValueError, "回退"):
            self.post()
        self.assertTrue(self.store.get_run(self.rid)["pending_acceptance"])
        self.git("branch", "-f", branch, head)
        self.check(self.post(), head)

    def test_new_worktree_commit_is_preserved_after_recovery(self):
        head = self.fault()
        self.enable_writes()
        wt = Path(self.run_before["worktree_path"])
        (wt/"later.txt").write_text("later")
        worktree_runner._git(wt, "add", "later.txt")
        worktree_runner._git(wt, "commit", "-qm", "later work")
        self.restart()
        run = self.store.get_run(self.rid)
        self.assertEqual(run["state"], "accepted")
        self.assertTrue(run["cleanup_pending"])
        self.assertIn("已变更", run["cleanup_error"])
        self.assertEqual((wt/"later.txt").read_text(), "later")
        self.assertEqual(self.git("rev-parse", "HEAD"), head)


    def test_legacy_submitted_row_requires_confirmation_and_skips_existing_merge(self):
        # Emulate a v6 database without the original notes or pending receipt.
        worktree_runner.merge_task_branch(self.root, self.rid)
        head = self.git("rev-parse", "HEAD")
        self.restart()
        self.assertEqual(self.store.get_run(self.rid)["state"], "submitted")
        git = worktree_runner._git
        def forbid_merge(repo, *args, **kwargs):
            if args[0] == "merge":
                self.fail("legacy confirmation issued another git merge")
            return git(repo, *args, **kwargs)
        with patch.object(worktree_runner, "_git", side_effect=forbid_merge):
            self.check(self.post(), head)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_two_service_instances_retry_same_acceptance(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        peer = WorkbenchService(self.root, hosts_override=fixtures.HOSTS)
        self.addCleanup(peer.shutdown)
        head = self.fault()
        self.enable_writes()
        barrier = threading.Barrier(2)
        def confirm(service):
            barrier.wait(5)
            return service.dispatch("POST", f"runs/{self.rid}/stages/s1/verdict", {}, self.request)["run"]
        with patch.object(worktree_runner, "merge_task_branch", side_effect=AssertionError("second merge")):
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(confirm, (self.service, peer)))
        for result in results:
            self.check(result, head)
        self.assertEqual(results[0]["stages"][0]["acceptance_receipt"], results[1]["stages"][0]["acceptance_receipt"])


    def test_checkout_changed_after_sqlite_prepare(self):
        base = self.git("rev-parse", "HEAD")
        original = self.git("branch", "--show-current")
        store = self.store
        mutate = store.mutate_run
        def change_branch(*args, **kwargs):
            result = mutate(*args, **kwargs)
            if result.get("pending_acceptance"):
                self.git("checkout", "-qb", "other-at-publication", base)
            return result
        with patch.object(store, "mutate_run", side_effect=change_branch):
            with self.assertRaisesRegex(ValueError, "切换或更新"):
                self.post()
        self.assertEqual(self.git("rev-parse", "HEAD"), base)
        self.assertEqual(self.git("rev-parse", original), base)


if __name__ == "__main__":
    unittest.main()
