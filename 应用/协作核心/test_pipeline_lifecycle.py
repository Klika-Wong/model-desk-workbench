"""Task lifecycle regressions with local subprocesses and a temporary WAL database."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from threading import Event
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import stage_executors as stages
from task_process import TaskProcess
from v6_store import V6Store
from workbuddy_executor import NativeChatClient


class PipelineLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)

    def test_cancel_after_opencode_closes_output(self):
        cancel, eof = Event(), Event()
        read_line = stages._next_line

        def observe(*args):
            result = read_line(*args)
            if result is None:
                eof.set()
            return result

        def launch(args, **kwargs):
            script = "import os,time; os.close(1); time.sleep(4)"
            # The Windows venv redirector retains stdout until its child exits.
            # Exercise EOF on the process under test, without that extra owner.
            exe = getattr(sys, "_base_executable", sys.executable) if os.name == "nt" else sys.executable
            return TaskProcess([exe, "-c", script], **kwargs)

        stage = dict(goal_id="goal", stage_id="s1", model="opencode-go/deepseek-v4.1-flash",
                     prompt="offline test")
        with patch.object(stages, "_next_line", observe), patch.object(stages, "TaskProcess", launch), \
                patch.object(stages, "resolve_opencode_cli", return_value=sys.executable), ThreadPoolExecutor() as pool:
            result = pool.submit(stages.run_opencode_stage, self.project, stage, None,
                                 timeout=0, cancel_event=cancel)
            self.assertTrue(eof.wait(3))
            cancel.set()
            self.assertTrue(result.result(timeout=1.5)["cancelled"])

    def test_timeout_even_when_output_queue_stays_ready(self):
        lines = Queue()
        lines.put("output")
        with self.assertRaises(TimeoutError):
            stages._next_line(lines, time.monotonic() - 1, "OpenCode stage")

    @unittest.skipUnless(os.name == "nt", "Windows job ownership")
    def test_native_close_waits_for_descendant_without_pipes(self):
        import win32job
        work = self.project / "work"
        work.mkdir()
        script = self.project / "wrapper.py"
        script.write_text(
            "import subprocess,sys\nfrom pathlib import Path\n"
            "subprocess.Popen([sys.executable,'-c',"
            "\"from pathlib import Path; import time; Path('ready').touch(); time.sleep(15)\"],"
            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
            "sys.stdin.buffer.read()\n", encoding="utf-8")
        ready = work / "ready"
        entered, release = Event(), Event()
        terminate = win32job.TerminateJobObject

        def delayed(job, code):
            entered.set()
            release.wait(5)
            terminate(job, code)

        with patch.object(win32job, "TerminateJobObject", delayed), ThreadPoolExecutor() as pool:
            client = NativeChatClient(dict(executable=sys.executable, cli=str(script)), work, self.project)
            try:
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(ready.exists())
                close = pool.submit(client.close)
                self.assertTrue(entered.wait(3))
                with self.assertRaises(PermissionError):
                    work.rename(self.project / "released")
                with self.assertRaises(TimeoutError):
                    close.result(timeout=.2)
                release.set()
                close.result(timeout=5)
                work.rename(self.project / "released")
                self.assertTrue(all(s.closed for s in (client.process.stdin, client.process.stdout, client.process.stderr)))
                self.assertTrue(all(not t.is_alive() for t in client.threads))
            finally:
                release.set()
                client.process.stop_windows_tree()
                client.close()

    def test_task_snapshot_during_uncommitted_write(self):
        store = V6Store(self.project, hosts_override={})
        run = store.create_run(dict(stages=[dict(host="local", model="test", prompt="offline")]))
        rid = run["run_id"]
        entered, release = Event(), Event()

        def write():
            with store.connect(write=True) as db:
                updated = store._load_run(db, rid)
                updated.update(state="running")
                updated["stages"][0]["state"] = "running"
                store._save_run(db, updated)
                entered.set()
                if not release.wait(8):
                    raise TimeoutError("writer barrier")

        with ThreadPoolExecutor() as pool:
            writer = pool.submit(write)
            try:
                self.assertTrue(entered.wait(3))
                second = pool.submit(store.mutate_run, rid, lambda r: r.update(title="second"))
                readers = [pool.submit(store.list_runs), pool.submit(store.get_run, rid),
                           pool.submit(store.active_run_ids), pool.submit(store.cancelled_run_ids, [rid])]
                rows, one, active, cancelled = [f.result(timeout=1) for f in readers]
                self.assertEqual(rows, [one])
                self.assertEqual((one["state"], one["stages"][0]["state"]), ("queued", "ready"))
                self.assertEqual((active, cancelled), ([], []))
                self.assertFalse(second.done())
            finally:
                release.set()
            writer.result(timeout=3)
            second.result(timeout=3)
        reopened = V6Store(self.project, hosts_override={})
        current = reopened.get_run(rid)
        self.assertEqual((current["state"], current["stages"][0]["state"], current["title"]),
                         ("running", "running", "second"))
        self.assertEqual(reopened.active_run_ids(), [rid])

    def test_snapshot_connections_during_wal_sidecar_turnover(self):
        store = V6Store(self.project, hosts_override={})
        run = store.create_run(dict(stages=[dict(host="local", model="test", prompt="offline")]))
        rid = run["run_id"]

        def read():
            for _ in range(160):
                row, = store.list_runs()
                self.assertEqual((row["run_id"], row["stages"][0]["stage_id"]), (rid, "s1"))

        with ThreadPoolExecutor() as pool:
            readers = [pool.submit(read) for _ in range(4)]
            for index in range(80):
                store.mutate_run(rid, lambda r: r.update(title=str(index)))
            for reader in readers:
                reader.result()
        self.assertEqual(store.get_run(rid)["title"], "79")
