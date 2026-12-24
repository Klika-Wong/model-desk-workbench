"""Isolated V6 access, job lifecycle and reference extraction."""
from pathlib import Path
import os
import sys
import threading
import unittest

import test_v6_backend as fixtures
from project_resources import learned_examples
from task_policy import active_attempt, policy
from v6_runner import _spawn, _readers, kill_process_tree


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.V6BackendTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)

    def submit(self, mgr, **opts):
        return mgr.create(dict(stages=[fixtures.stage()], isolate_worktree=False, **opts))["run_id"]

    def test_foreign_root_blocks_read_dispatch_and_report(self):
        from artifact_acceptance import report
        hits = []
        mgr = self.f.manager(lambda *a, **kw: hits.append(True))
        rid = self.submit(mgr, auto_start=False)
        other = self.f.root.parent / "other"
        other.mkdir()
        (other / "note.txt").write_text("foreign")
        self.f.store.mutate_run(rid, lambda r: r.update(worktree_path=str(other)))
        with self.assertRaises(ValueError):
            mgr.diff(rid, "note.txt")
        with self.assertRaises(ValueError):
            report(self.f.root, rid, "s1")
        mgr.start(rid)
        run = mgr.wait(rid)
        self.assertEqual(run["state"], "failed")
        self.assertFalse(hits)

    def test_native_fault_status_is_unknown_even_after_apparent_success(self):
        from types import SimpleNamespace
        from task_policy import Attempt
        attempt = Attempt(policy({}), self.f.root)
        attempt.processes.append(SimpleNamespace(task_stats={"exit_code":-1073741819}))
        result = {"ok":True}
        attempt.finish(result, False)
        self.assertFalse(result["ok"])
        self.assertTrue(result["result_unknown"])
        self.assertIn("0xC0000005", result["isolation_error"])

    def test_artifact_and_policy_validation(self):
        mgr = self.f.manager()
        for name in (".workbench-connector/state", ".GiT/index", "a/../private", "file.txt:other",
                     ".workbench-memory/note", "dir/.workbench/log"):
            spec = fixtures.stage()
            spec["expected_artifacts"] = [name]
            with self.assertRaises(ValueError):
                mgr.create(dict(stages=[spec], isolate_worktree=False, auto_start=False))
        for raw in ({"cpu_percent": 0}, {"seconds": True}, {"memory_mb": 20},
                    {"processes": -1}, {"read_only": 1}, {"unknown": "x"}, None):
            with self.assertRaises(ValueError):
                self.submit(mgr, auto_start=False, execution_policy=raw)
        rid = self.submit(mgr, auto_start=False)
        with self.assertRaises(ValueError):
            mgr.diff(rid, ".workbench-connector/v6_workbench.sqlite3")
        self.assertEqual(self.f.store.get_run(rid)["execution_policy"], policy({}))

    def test_accepted_repeated_steps_are_local_and_do_not_store_arguments(self):
        seen = []
        def invoke(selection, cwd, prompt, emit, cancel, **kw):
            seen.append(kw["read_only"])
            attempt = active_attempt()
            for name in ("command_execution", "command_execution", "private-name", "web_search"):
                attempt.observe("codex", {"type":"item.completed","item":{"type":name,"args":"fixture-secret"}})
            return dict(ok=True, output="private-reply")
        mgr = self.f.manager(invoke)
        for i in range(2):
            rid = self.submit(mgr, execution_policy={"read_only":True})
            run = mgr.wait(rid)
            self.assertEqual(run["state"], "submitted", run["stages"][0]["error"])
            self.assertEqual(learned_examples(self.f.root), [])
            run = mgr.verdict(rid, "s1", {"action":"accept"})
            self.assertEqual(run["state"], "accepted")
        self.assertEqual(seen, [True,True])
        self.assertIsNone(active_attempt())
        hints = learned_examples(self.f.root, "项目经验")
        self.assertEqual(len(hints), 1)
        self.assertIn("运行命令 → 搜索资料", hints[0]["shortcut"])
        self.assertNotIn("private", str(hints))
        self.assertNotIn("fixture-secret", str(hints))
        self.assertFalse(learned_examples(self.f.root.parent))
        self.assertFalse(learned_examples(self.f.root, "无关词"))
        client, app = self.f.client()
        with client:
            result = client.get("/api/v6/workspace/resources/skills", params={"project": str(self.f.root)})
            self.assertEqual(result.status_code, 200)
            examples = [e for skill in result.json()["skills"] for e in skill.get("examples", [])]
            self.assertTrue(any(e["start"].startswith("项目经验") for e in examples))
        with self.f.store.connect() as db:
            self.assertEqual(db.execute("SELECT DISTINCT steps FROM v6_examples").fetchall()[0][0],
                             "运行命令|搜索资料")

    @unittest.skipUnless(os.name=="nt", "Windows job")
    def test_output_overflow_blocks_automatic_replay(self):
        hits = []
        def invoke(selection, cwd, prompt, emit, cancel, **kw):
            hits.append(True)
            p = _spawn([sys.executable, "-c", "print('a'*50000,end='')"], cwd)
            p.stdin.close()
            events, threads = _readers(p)
            for thread in threads:
                thread.join(6)
                self.assertFalse(thread.is_alive())
            kill_process_tree(p)
            return dict(ok=True,output="ignored")
        mgr = self.f.manager(invoke)
        rid = self.submit(mgr, execution_policy={"output_kib":16})
        run = mgr.wait(rid)
        self.assertEqual(hits, [True])
        self.assertEqual(run["state"], "pending_recovery", run["stages"][0]["error"])
        self.assertIn("输出", run["stages"][0]["error"])

    @unittest.skipUnless(os.name=="nt", "Windows job")
    def test_time_limit_terminates_only_own_tree(self):
        import win32job
        barrier = threading.Barrier(2, timeout=10)
        def invoke(selection, cwd, prompt, emit, cancel, **kw):
            values = active_attempt().values
            short = values["seconds"] == 2
            program = ("import subprocess,sys,time; "
                       "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(12)']); "
                       "print(child.pid,flush=True);time.sleep(12)") if short else "import time; time.sleep(2.8); print('sibling')"
            barrier.wait()
            with _spawn([sys.executable, "-c", program], cwd) as p:
                self.assertTrue(win32job.IsProcessInJob(int(p._handle), None))
                out, _ = p.communicate(timeout=8)
                return dict(ok=p.returncode==0, output=out)
        mgr = self.f.manager(invoke)
        first = self.submit(mgr, execution_policy={"seconds":2,"memory_mb":128,"processes":5,"cpu_percent":15})
        second = self.submit(mgr, execution_policy={"seconds":10})
        a,b = mgr.wait(first),mgr.wait(second)
        self.assertEqual(a["state"],"pending_recovery",a["stages"][0]["error"])
        first_stats = a["stages"][0]["execution_stats"][0]
        self.assertTrue(first_stats["timeout"])
        self.assertEqual(first_stats["cpu_percent"], 15)
        self.assertEqual((first_stats["memory_mb"], first_stats["processes"]), (128, 5))
        import win32api, win32event
        pid = int(a["stages"][0]["output"].strip())
        try:
            child = win32api.OpenProcess(0x100000, False, pid)
        except win32api.error as exc:
            self.assertEqual(exc.winerror, 87)
        else:
            try:
                self.assertEqual(win32event.WaitForSingleObject(child, 1000), win32event.WAIT_OBJECT_0)
            finally:
                child.Close()
        self.assertEqual(b["state"],"submitted",b["stages"][0]["error"])
        self.assertEqual(b["stages"][0]["output"].strip(),"sibling")
        self.assertGreater(b["stages"][0]["execution_stats"][0]["peak_bytes"],0)
