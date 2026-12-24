"""Local desktop state must not block permissions or deliver a different turn."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from v6_server import create_app, TaskProjectConflict


class DesktopWaitTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.project = Path(root.name).resolve()
        self.svc = create_app(self.project,hosts_override={}).state.service
        self.addCleanup(self.svc.shutdown)
        self.chat = self.svc.context(self.project)["agy"]
        self.chat.state["phase"] = "running"
        self.chat.session = "one"
        self.chat._start_activity()

    def call(self, **kw):
        data = dict(project=str(self.project),topic="project",session="one",action="state",wait_seconds=1)
        return self.svc.dispatch("POST","agy/agent",{},dict(data,**kw))

    def test_return_immediately_for_approval_error_or_saturation(self):
        t = time.monotonic()
        self.assertEqual(self.call(wait_seconds=0)["phase"],"running")
        self.chat.state["permissions"] = [{"id":1}]
        self.assertEqual(self.call()["permissions"][0]["id"],1)
        self.chat.state.update(permissions=[],error="offline")
        self.assertEqual(self.call()["error"],"offline")
        self.chat.state["error"] = ""
        for _ in range(4):
            self.assertTrue(self.svc._state_waits.acquire(False))
        self.assertEqual(self.call()["phase"],"running")
        self.assertLess(time.monotonic()-t, .8)

    def test_deadline_never_resends(self):
        t = time.monotonic()
        self.assertEqual(self.call()["phase"],"running")
        self.assertGreaterEqual(time.monotonic()-t,.95)
        self.assertEqual(self.chat.state["messages"],[])

    def test_permission_during_wait(self):
        def grant_needed():
            with self.chat.lock:
                self.chat.state["permissions"] = [{"id":2}]
        timer = threading.Timer(.12,grant_needed)
        timer.start()
        self.addCleanup(timer.join)
        t = time.monotonic()
        self.assertEqual(self.call()["permissions"][0]["id"],2)
        self.assertLess(time.monotonic()-t,.8)

    def test_stale_binding_and_invalid_wait(self):
        for data in (dict(topic="other"),dict(session="old"),dict(workdir=str(self.project/"other"))):
            with self.assertRaises(TaskProjectConflict):
                self.call(**data)
        for data in (dict(wait_seconds=7),dict(wait_seconds=-1),dict(wait_seconds=True),dict(action="prompt")):
            with self.assertRaises(ValueError):
                self.call(**data)

    def test_changed_turn(self):
        def change():
            with self.chat.lock:
                self.chat._start_activity()
        timer = threading.Timer(.12,change)
        timer.start()
        self.addCleanup(timer.join)
        with self.assertRaises(TaskProjectConflict):
            self.call()

