"""Open the same temporary project through V5 and V6 in independent processes."""
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_run_ownership import service
from test_v6_backend import stage, fake_runner
from stage_controller import StageController


def v6_worker(root, goal, pipe, release):
    n = 0
    def run(*args, **kw):
        nonlocal n
        n += 1
        if not release.wait(20):
            raise TimeoutError("fixture gate")
        return fake_runner(*args, **kw)
    from PySide6.QtWidgets import QApplication
    from contextlib import ExitStack
    import v6_window
    from v6_server import ServerHandle
    from test_v6_backend import HOSTS
    import httpx
    qt = QApplication.instance() or QApplication([])
    patches = ExitStack()
    def make_server(project, **kw):
        kw["desktop_chat"] = False
        return ServerHandle(project, runner_override=run, hosts_override=HOSTS, **kw)
    patches.enter_context(patch("workspace_hub.import_desktop_projects"))
    patches.enter_context(patch.object(v6_window, "ServerHandle", make_server))
    patches.enter_context(patch.object(v6_window.WorkbenchV6Window, "_connect_projects"))

    window = v6_window.WorkbenchV6Window(root)
    window.show()
    qt.processEvents()
    app = window.server.app.state.service
    try:
        mgr = app.context()["runs"]
        run_id = mgr.create(dict(stages=[stage()], isolate_worktree=False))["run_id"]
        deadline = time.monotonic() + 16
        while not n and time.monotonic() < deadline:
            time.sleep(.01)
        pipe.send((os.getpid(), run_id, StageController(root).get_goal(goal)["stages"][0]["state"], n))
        with httpx.Client(base_url=f"http://127.0.0.1:{window.server.port}",trust_env=False,
                          headers={"X-WB-Nonce":window.server.auth_nonce}) as client:
            reply=client.get("/api/v6/bootstrap")
            reply.raise_for_status()
        until=time.monotonic()+20
        while not release.is_set() and time.monotonic()<until:
            qt.processEvents()
            time.sleep(.01)
        pipe.send((mgr.wait(run_id)["state"], n))
    finally:
        window.close()
        until=time.monotonic()+8
        while window.isVisible() and time.monotonic()<until:
            qt.processEvents()
            time.sleep(.01)
        window.server.stop()
        patches.close()
        assert not window.isVisible(), "V6 window did not finish closing"


class MixedShellTests(unittest.TestCase):
    def test_two_shells_running_and_reopening(self):
        from test_single_run import QApplication, card, write_cards
        from web_shell import WebShellWindow
        from v6_store import V6Store
        app = QApplication.instance() or QApplication([])
        def until(fn):
            deadline = time.monotonic() + 16
            while not fn() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
            self.assertTrue(fn())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            write_cards(root, [card("codex","gpt-6-astra")])
            first = WebShellWindow(root, lambda _: None)
            first.show()
            active, finish = threading.Event(), threading.Event()
            calls = []
            def runner(*a, **kw):
                calls.append(1)
                active.set()
                return dict(ok=finish.wait(20), output="fixture")
            ctx = multiprocessing.get_context("spawn")
            rx, tx = ctx.Pipe(False)
            release = ctx.Event()
            with patch("stage_executors.run_codex_stage", runner):
                goal = json.loads(first.bridge.createStageGoal("goal","codex","gpt-6-astra","medium","fixture","proof"))["goal"]["goal_id"]
                self.assertTrue(json.loads(first.bridge.runStage(goal,"s1"))["accepted"])
                until(active.is_set)
                proc = ctx.Process(target=v6_worker,args=(root,goal,tx,release))
                proc.start()
                try:
                    until(rx.poll)
                    pid, rid, old_state, n = rx.recv()
                    self.assertNotEqual(pid,os.getpid())
                    self.assertEqual((old_state,n),("in_flight",1))
                    self.assertFalse(first.close())
                    finish.set()
                    until(lambda:not first.isVisible())
                    second = WebShellWindow(root, lambda _: None)
                    try:
                        self.assertEqual(StageController(second.bridge.project).get_goal(goal)["stages"][0]["state"],"submitted")
                        self.assertEqual(V6Store(root).get_run(rid)["stages"][0]["state"],"running")
                        release.set()
                        until(rx.poll)
                        self.assertEqual(rx.recv(),("submitted",1))
                    finally:
                        second.close()
                    self.assertEqual(calls,[1])
                finally:
                    finish.set()
                    release.set()
                    proc.join(8)
                    if proc.is_alive():
                        proc.terminate()
                        proc.join(4)
                    until(lambda:first.bridge._stage_job is None)
                    first.close()
                    tx.close()
                    rx.close()
                self.assertEqual(proc.exitcode,0)
                reopened = service(root)
                try:
                    self.assertEqual(reopened.context()["store"].get_run(rid)["state"],"submitted")
                    self.assertEqual(len(StageController(root).get_goal(goal)["dispatches"]),1)
                finally:
                    reopened.shutdown()
