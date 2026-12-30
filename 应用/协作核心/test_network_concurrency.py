"""Network configuration writes must not stall the desktop HTTP service."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from v6_server import ServerHandle


class NetworkConcurrencyTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch("history_retention.scheduled_projects"))
        self.server = ServerHandle(root, hosts_override={}).start()
        self.addCleanup(self.server.stop)
        deadline = monotonic() + 5
        while not self.server.server.started and monotonic() < deadline:
            sleep(.01)
        self.assertTrue(self.server.server.started)
        self.service = self.server.app.state.service
        self.epoch = 0
        self.workers = ThreadPoolExecutor(max_workers=5)
        self.addCleanup(self.workers.shutdown)
        self.started = Event()
        self.release = Event()
        self.addCleanup(self.release.set)

    def request(self, path, data=None, *, expected=200):
        conn = HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        try:
            epoch = str(self.epoch)
            url = path + "?project_epoch=" + epoch if path == "events" else path
            conn.request("GET" if data is None else "POST", "/api/v6/" + url,
                         None if data is None else json.dumps(data),
                         {"X-WB-Nonce": self.server.auth_nonce, "Content-Type": "application/json",
                          "X-WB-Project-Epoch": epoch})
            response = conn.getresponse()
            self.assertEqual(response.status, expected)
            if path == "events":
                return response.readline().decode().strip()
            result = json.load(response)
            if path == "bootstrap":
                self.epoch = result["project_epoch"]
            return result
        finally:
            conn.close()

    def slow_setting(self, *_):
        self.started.set()
        if not self.release.wait(10):
            raise RuntimeError("test did not release simulated configuration write")

    def check_reads_during_write(self, path, data):
        writer = self.workers.submit(self.request, path, data)
        try:
            self.assertTrue(self.started.wait(3))
            reads = [self.workers.submit(self.request, p) for p in ("runs", "bootstrap", "events")]
            self.assertEqual(reads[0].result(timeout=3)["runs"], [])
            self.assertEqual(reads[1].result(timeout=3)["active_project"]["path"], str(self.service.root))
            self.assertEqual(reads[2].result(timeout=3), "event: ping")
            self.assertFalse(writer.done())
        finally:
            self.release.set()
        return writer.result(timeout=5)

    def check_active_reads_during_select(self, module, attribute):
        from importlib import import_module
        original = getattr(import_module(module), attribute)
        root = self.service.root
        target = root / "target"
        target.mkdir()
        old_run = self.service.context()["store"].create_run(dict(
            stages=[dict(host="fixture", model="fixture", prompt="read-only fixture")]))
        def delayed(*args, **kwargs):
            self.slow_setting()
            return original(*args, **kwargs)
        with patch(module + "." + attribute, delayed):
            selection = self.workers.submit(self.request, "projects/select", {"path": str(target)})
            try:
                self.assertTrue(self.started.wait(5))
                reads = [self.workers.submit(self.request, p) for p in ("runs", "bootstrap", "events")]
                self.assertEqual([r["run_id"] for r in reads[0].result(timeout=3)["runs"]], [old_run["run_id"]])
                snapshot = reads[1].result(timeout=3)
                self.assertEqual(snapshot["active_project"]["path"], str(root))
                self.assertEqual(snapshot["runs"][0]["run_id"], old_run["run_id"])
                self.assertEqual(reads[2].result(timeout=3), "event: ping")
                self.assertFalse(selection.done())
            finally:
                self.release.set()
            self.assertEqual(selection.result(timeout=6)["active_project"]["path"], str(target))
        self.assertEqual(self.request("bootstrap")["active_project"]["path"], str(target))
        self.assertEqual(self.request("runs")["runs"], [])

    def test_reads_during_first_project_open(self):
        self.check_active_reads_during_select("v6_server", "V6Store")

    def test_reads_during_project_setup(self):
        self.check_active_reads_during_select("project_setup", "setup")

    def test_reads_during_directory_registration(self):
        self.check_active_reads_during_select("worktree_runner", "add_workspace_root")

    def test_failed_registration_keeps_previous_project_and_can_retry(self):
        target = self.service.root / "retry"
        target.mkdir()
        with patch("worktree_runner.add_workspace_root", side_effect=OSError("fixture registration failure")):
            with self.assertRaisesRegex(OSError, "fixture registration failure"):
                self.service.dispatch("POST", "projects/select", {}, {"path": str(target)})
        self.assertEqual(self.request("bootstrap")["active_project"]["path"], str(self.service.root))
        self.assertNotIn(str(target), [r["path"] for r in self.service.roots()])
        self.assertEqual(self.request("projects/select", {"path": str(target)})["active_project"]["path"], str(target))

    def test_remove_waits_for_selection_to_publish(self):
        root = self.service.root
        target = root / "overlap"
        target.mkdir()
        import worktree_runner
        original = worktree_runner.add_workspace_root
        remove_started = Event()
        def register(*args):
            self.slow_setting()
            return original(*args)
        def remove():
            remove_started.set()
            return self.request("projects/remove", {"path": str(target)}, expected=409)
        with patch("worktree_runner.add_workspace_root", register):
            select = self.workers.submit(self.request, "projects/select", {"path": str(target)})
            try:
                self.assertTrue(self.started.wait(5))
                later = self.workers.submit(remove)
                self.assertTrue(remove_started.wait(3))
                self.assertEqual(self.request("bootstrap")["active_project"]["path"], str(root))
                self.assertFalse(later.done())
            finally:
                self.release.set()
            self.assertEqual(select.result(timeout=6)["active_project"]["path"], str(target))
            # The queued removal was issued against the previous selection.
            self.assertFalse(later.result(timeout=6)["ok"])
            self.assertEqual(self.request("bootstrap")["active_project"]["path"], str(target))
            self.assertEqual(self.request("projects/remove", {"path": str(target)})["active_project"]["path"], str(root))
        self.assertNotIn(str(target), [r["path"] for r in self.service.roots()])

    def test_memory_setup_does_not_block_active_reads(self):
        with patch("project_setup.setup", side_effect=lambda *_: (self.slow_setting() or {})), \
                patch("claude_connection.register_projects", return_value={str(self.service.root): "fixture"}):
            self.check_reads_during_write("memory/setup", {"project": str(self.service.root)})

    def test_reads_during_gateway_stop(self):
        with patch("first_use.save_network"), patch("first_use.network_state", return_value=({}, "")), \
                patch("workbuddy_gateway.stop_desktop_gateway", side_effect=self.slow_setting):
            self.check_reads_during_write("network/settings", {"gateway": False})

    def test_reads_during_client_route_update(self):
        def apply(*args):
            self.slow_setting(*args)
            return {"clients": []}
        with patch("desktop_routes.apply_client", side_effect=apply):
            result = self.check_reads_during_write("network/client-routes", {"client": "codex", "model": None})
            self.assertEqual(result["clients"], [])

    def test_waiting_event_connection_does_not_occupy_event_loop(self):
        original = self.service.bound_context

        def waiting_context(*args, **kwargs):
            self.started.set()
            return original(*args, **kwargs)

        with patch.object(self.service, "bound_context", side_effect=waiting_context), \
                patch("desktop_routes.client_routes", return_value={"clients": []}):
            with self.service.lock:
                stream = self.workers.submit(self.request, "events")
                self.assertTrue(self.started.wait(3))
                other = self.workers.submit(self.request, "network/client-routes")
                self.assertEqual(other.result(timeout=3)["clients"], [])
            self.assertEqual(stream.result(timeout=3), "event: ping")

    def test_configuration_writes_stay_serialized(self):
        second_request = Event()
        applied = Event()
        dispatch = self.service.dispatch

        def observed_dispatch(method, path, query, data):
            if path == "network/client-routes":
                second_request.set()
            return dispatch(method, path, query, data)

        def apply(*args):
            applied.set()
            return {"clients": []}

        with patch.object(self.service, "dispatch", side_effect=observed_dispatch), \
                patch("desktop_routes.apply_client", side_effect=apply), patch("first_use.save_network"), \
                patch("first_use.network_state", return_value=({}, "")), \
                patch("workbuddy_gateway.stop_desktop_gateway", side_effect=self.slow_setting):
            first = self.workers.submit(self.request, "network/settings", {"gateway": False})
            try:
                self.assertTrue(self.started.wait(3))
                second = self.workers.submit(self.request, "network/client-routes", {"client": "codex", "model": None})
                self.assertTrue(second_request.wait(3))
                self.assertFalse(applied.wait(.2))
            finally:
                self.release.set()
            self.assertTrue(first.result(timeout=5)["ok"])
            self.assertTrue(second.result(timeout=5)["ok"])
            self.assertTrue(applied.is_set())


if __name__ == "__main__":
    unittest.main()
