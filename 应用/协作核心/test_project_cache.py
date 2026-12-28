"""Idle eviction regression tests. Only synthetic projects, no real host or terminal."""
import asyncio
from concurrent.futures import ThreadPoolExecutor, Future
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from starlette.requests import Request
from sse_starlette.sse import EventSourceResponse
from v6_server import create_app


class ProjectCacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "root"
        self.root.mkdir()
        with patch("workspace_hub.import_desktop_projects"), patch("v6_server.recover_stage_context"):
            self.app = create_app(self.root, hosts_override={}, sessions_root=self.base / "sessions")
        self.service = self.app.state.service
        self.addCleanup(self.service.shutdown)
        self.a, self.b = self.base / "a", self.base / "b"
        for path in (self.a, self.b):
            path.mkdir()
        self.ctx = self.service.context(self.a)

    def sweep(self):
        return self.service.reclaim_idle(max_idle=0, idle_seconds=0)["reclaimed"]

    def test_lru_expiry_and_reopen(self):
        s = self.service
        s.context(self.b)
        s.context(self.a)
        self.assertEqual(s.reclaim_idle(max_idle=1)["reclaimed"], 1)
        self.assertNotIn(str(self.b), s.projects)
        self.assertEqual(s.reclaim_idle(idle_seconds=0)["reclaimed"], 1)
        self.assertEqual(set(s.projects), {str(self.root)})
        self.assertFalse(self.ctx["bus"].closed.is_set())
        self.assertIsNot(s.context(self.a), self.ctx)
        with s.project_lock:
            s.activate(self.a)
        self.assertEqual(self.sweep(), 0)
        self.assertEqual(s.cache_status()["reclaimed_total"], 2)

    def test_protections_and_fail_closed(self):
        c = self.ctx
        chat, term, runs, bus = (c[k] for k in ("agy", "terminal", "runs", "bus"))
        for obj, attr, value in [
                (chat, "session", "session"), (chat, "read_grant", {"deadline": 1}),
                (chat, "state", dict(phase="offline", permissions=[{}])),
                (chat, "state", dict(phase="connecting", permissions=[])),
                (term, "sessions", {"x": {"thread": threading.current_thread()}}),
                (term, "sessions", {"x": {"cwd": str(self.a / "subdirectory")}}),
                (runs, "activity", {"x": {}}), (runs, "threads", {"x": threading.current_thread()}),
                (c["store"], "_probe", Future()),
                (self.service, "dialogue_activity", {"x": {"project": str(self.a)}})]:
            with self.subTest(attr=attr), patch.object(obj, attr, value):
                self.assertEqual(self.sweep(), 0)
        q = bus.subscribe()
        self.assertEqual(self.sweep(), 0)
        bus.unsubscribe(q)
        with patch.object(c["store"], "active_run_ids", return_value=["run"]):
            self.assertEqual(self.sweep(), 0)
        with patch.object(c["store"], "active_run_ids", side_effect=sqlite3.OperationalError()):
            self.assertEqual(self.sweep(), 0)
        self.assertEqual(self.sweep(), 1)

    def test_stale_transport_does_not_pin_history_or_change_unfinished_records(self):
        from task_dialogue import rows
        store, chat = self.ctx["store"], self.ctx["agy"]
        binding = "agy_session:" + str(self.a).casefold() + ":topic"
        store.set_value(binding, "session")
        draft = dict(run_id="draft", state="pending", stages=[
            dict(stage_id="stage", seq=0, state="pending", prompt="unsent")])
        with store.connect(write=True) as db:
            store._save_run(db, draft)
            db.execute("""INSERT INTO task_dialogue_turns
                (id,task,host,role,model,scope,native,status,question,answer,receipt,changed,usage)
                VALUES('turn','topic','antigravity','chat','test','local','session','pending',
                       'question','partial','{}','[]','{}')""")
        before = rows(store, "topic", "antigravity")
        self.assertEqual(before[0]["answer"], "partial")
        process = Mock()
        process.poll.return_value = None
        with patch.object(chat, "proc", process), patch.object(chat, "session", "session"), \
                patch.object(chat, "pending", {1: lambda _: None}), \
                patch.dict(chat.state, phase="error"):
            self.assertEqual(self.sweep(), 0)
            process.poll.return_value = 1
            self.assertEqual(self.sweep(), 1)
        process.kill.assert_not_called()
        reopened = self.service.context(self.a)["store"]
        self.assertEqual(reopened.get_value(binding), "session")
        self.assertEqual(reopened.get_run("draft"), draft)
        self.assertEqual(rows(reopened, "topic", "antigravity"), before)

    def test_cancelled_sse_open_cannot_leave_a_late_worker_pin(self):
        s = self.service
        async def run():
            with s.project_lock:
                s.activate(self.a)
            endpoint = next(route.endpoint for route in self.app.routes if route.path.endswith("/events"))
            for late in (True, False):
                delayed = []
                async def cancel(fn, *args, **kwargs):
                    if late:
                        delayed.append(lambda: fn(*args, **kwargs))
                    else:
                        fn(*args, **kwargs)
                    raise asyncio.CancelledError()
                with patch("v6_server.run_in_threadpool", cancel), self.assertRaises(asyncio.CancelledError):
                    await endpoint(Request(dict(type="http", headers=[], query_string=b"project_epoch=1")))
                for complete in delayed:
                    complete()
                self.assertFalse(s._pins)
            with s.project_lock:
                s.activate(self.root)
            self.assertEqual(self.sweep(), 1)
        asyncio.run(run())

    def test_request_survives_project_switch_and_failure(self):
        s = self.service
        ready, resume = threading.Event(), threading.Event()
        def request(*args):
            s.bound_context(None)
            ready.set()
            resume.wait(5)
            raise ValueError("test")
        with s.project_lock:
            s.activate(self.a)
        with patch.object(s, "_dispatch", request), ThreadPoolExecutor(1) as pool:
            task = pool.submit(s.dispatch, "GET", "memory", {}, {})
            try:
                self.assertTrue(ready.wait(3))
                with s.project_lock:
                    s.activate(self.root)
                self.assertEqual(self.sweep(), 0)
            finally:
                resume.set()
            self.assertRaises(ValueError, task.result)
        self.assertEqual(self.sweep(), 1)

    def test_locked_database_retained_without_waiting_for_writer(self):
        store = self.ctx["store"]
        with closing(sqlite3.connect(store.path)) as writer, ThreadPoolExecutor(1) as pool:
            # Ordinary WAL writers do not block snapshots. Force an exclusive lock.
            writer.execute("PRAGMA journal_mode=DELETE")
            writer.execute("BEGIN EXCLUSIVE")
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    store.active_run_ids(timeout=0)
                self.assertEqual(pool.submit(self.sweep).result(2), 0)
                self.assertIs(self.service.projects[str(self.a)], self.ctx)
            finally:
                writer.rollback()
        with store._task_snapshot() as db:
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 30000)
        self.assertEqual(self.sweep(), 1)

    def test_racing_access_during_database_check(self):
        s = self.service
        def check(*, timeout):
            self.assertEqual(timeout, 0)
            with ThreadPoolExecutor(1) as pool:
                self.assertIs(pool.submit(s.context, self.a).result(3), self.ctx)
            return []
        with patch.object(self.ctx["store"], "active_run_ids", check):
            self.assertEqual(self.sweep(), 0)
        self.assertEqual(self.sweep(), 1)

    def test_events_hold_before_subscription_and_release_on_disconnect(self):
        s = self.service
        async def run():
            with s.project_lock:
                s.activate(self.a)
            events = next(route.endpoint for route in self.app.routes if route.path.endswith("/events"))
            response = await events(Request(dict(type="http", headers=[], query_string=b"project_epoch=1")))
            with s.project_lock:
                s.activate(self.root)
            self.assertEqual(self.sweep(), 0)
            with patch.object(EventSourceResponse, "__call__", side_effect=asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    await response({}, None, None)
            self.assertEqual(self.sweep(), 1)
        asyncio.run(run())
