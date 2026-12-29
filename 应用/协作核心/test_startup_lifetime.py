"""Offline regression checks for startup probes and Windows handle ownership."""
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import claude_connection
from company_usage import CompanyUsage
import machine_status
import workbuddy_host_bridge as bridge


class StartupTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_harness_status_never_starts_a_console(self):
        with patch.object(machine_status, "installed_harness", return_value=Path("fixture.exe")), \
                patch("win32ts.WTSEnumerateProcesses", return_value=[(1, 5, "DEEPSEEK HARNESS.EXE", None)]) as rows, \
                patch("subprocess.run", side_effect=AssertionError("unexpected console")):
            self.assertTrue(machine_status.harness_running())
            rows.return_value = [(1, 6, "other.exe", None)]
            self.assertFalse(machine_status.harness_running())

    @patch.object(claude_connection, "_WINDOWS", True)
    def test_no_registration_when_config_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CLAUDE_CONFIG_DIR=temp), \
                patch("shutil.which", return_value=sys.executable), patch("subprocess.run") as launch:
            project = Path(temp)
            for invalid in ("{", "[]", '{"projects":null}'):
                (project / ".claude.json").write_text(invalid, encoding="utf8")
                result = claude_connection.register_projects(project, [project])
                self.assertEqual(result[str(project)], "configuration_unreadable")
                launch.assert_not_called()

    @patch.object(claude_connection, "_WINDOWS", True)
    def test_deduplicate_and_stop_registration(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CLAUDE_CONFIG_DIR=temp), \
                patch("shutil.which", return_value=sys.executable), patch("subprocess.run") as launch:
            root = Path(temp)
            stop = threading.Event()
            def run(*args, **kwargs):
                stop.set()
                return subprocess.CompletedProcess([], 0)
            launch.side_effect = run
            result = claude_connection.register_projects(root, [root, root, root / "other"], stopped=stop.is_set)
            self.assertEqual(result, {temp: "registered"})
            launch.assert_called_once()

    def test_overlapping_meter_requests_share_one_scan(self):
        usage = CompanyUsage()
        entered, finish = threading.Event(), threading.Event()
        def scan(*args):
            entered.set()
            self.assertTrue(finish.wait(4))
            return {}, set()
        joined = threading.Event()
        class ObservedFuture(Future):
            def result(self, timeout=None):
                joined.set()
                return super().result(timeout)
        with patch("company_usage.Future", ObservedFuture), \
                patch.object(usage, "_records", side_effect=scan) as reads, ThreadPoolExecutor(2) as pool:
            first = pool.submit(usage.today)
            self.assertTrue(entered.wait(2))
            second = pool.submit(usage.today)
            try:
                self.assertTrue(joined.wait(2))
            finally:
                finish.set()
            self.assertEqual(first.result(), second.result())
            self.assertEqual(reads.call_count, 1)
            usage.today(date(2001, 2, 3))
            self.assertEqual(reads.call_count, 2)

    def test_meter_can_retry_after_scan_error(self):
        usage = CompanyUsage()
        with patch.object(usage, "_records", side_effect=[OSError(), ({}, set())]):
            with self.assertRaises(OSError):
                usage.today()
            self.assertEqual(usage.today()["calls"], 0)

    @patch.object(claude_connection, "_WINDOWS", True)
    def test_duplicate_projects_and_existing_registration(self):
        import json
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, CLAUDE_CONFIG_DIR=temp), \
                patch("shutil.which", return_value=sys.executable), patch("subprocess.run") as launch:
            root = Path(temp)
            launch.return_value.returncode = 0
            claude_connection.register_projects(root, [root, str(root)])
            launch.assert_called_once()
            args = launch.call_args.args[0]
            entry = {"command": args[-7], "args": args[-6:]}
            key = str(root.resolve()).upper() if os.name == "nt" else str(root.resolve())
            conf = {"projects": {key: {"mcpServers": {"personal-workbench": entry}}}}
            (root / ".claude.json").write_text(json.dumps(conf), encoding="utf8")
            self.assertEqual(claude_connection.register_projects(root, [root])[temp], "existing")
            launch.assert_called_once()


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "桌面程序"))
        cls.addClassCleanup(sys.path.pop, 0)
        import v6_window
        cls.window = v6_window.WorkbenchV6Window

    @unittest.skipUnless(os.name == "nt", "Windows")
    def test_closed_workbuddy_does_not_spawn_helper(self):
        with patch("win32gui.FindWindow", return_value=0), patch("subprocess.run") as launch:
            self.assertIn("未打开", self.window._workbuddy_status())
            launch.assert_not_called()

    def test_project_probes_are_serial_and_cancel_on_close(self):
        host = Mock(_closing=False, _connection_lock=threading.Lock(),
                    _connection_paths={}, _connection_worker=False)
        first, second = Path("first"), Path("second")
        def check(paths):
            if paths == [first]:
                self.window._connect_projects(host, [first, second])
            else:
                host._closing = True
                self.window._connect_projects(host, [Path("after-close")])
        host._check_connections.side_effect = check
        with patch("v6_window.threading.Thread") as spawn:
            self.window._connect_projects(host, [first, first])
            self.window._drain_connections(host)
            spawn.assert_called_once()
        self.assertEqual([x.args[0] for x in host._check_connections.call_args_list], [[first], [second]])
        self.assertFalse(host._connection_worker)
        self.assertFalse(host._connection_paths)

    def test_stop_suppresses_late_health_results(self):
        from connection_settings import ConnectionSettings
        host = Mock(busy=False)
        ConnectionSettings.stop(host)
        host.timer.stop.assert_called_once()
        with patch("connection_settings.threading.Thread") as worker:
            ConnectionSettings.check(host)
            ConnectionSettings.display(host, 0, {})
            worker.assert_not_called()
            host.check.assert_not_called()


class LifetimeTests(unittest.TestCase):
    def test_timeout_allows_second_wait(self):
        data = Mock()
        process = bridge.OwnedHostProcess(Mock(), data, 55, {"pid": 5})
        data.api.WaitForSingleObject.side_effect = [258, 0]
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(.1)
        data.api.CloseHandle.assert_not_called()
        self.assertEqual(process.wait(.1), 0)
        self.assertEqual(process.wait(.1), 0)
        data.api.CloseHandle.assert_called_once_with(55)

    def test_wait_and_release_do_not_close_an_in_use_handle(self):
        control, data = Mock(), Mock()
        process = bridge.OwnedHostProcess(control, data, 123, {"pid": 42})
        waiting, finish = threading.Event(), threading.Event()
        def wait(handle, timeout):
            waiting.set()
            self.assertTrue(finish.wait(4))
            return 0
        data.api.WaitForSingleObject.side_effect = wait
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(process.wait, 3)
            try:
                self.assertTrue(waiting.wait(2))
                process.release()
                data.api.CloseHandle.assert_not_called()
            finally:
                finish.set()
            self.assertEqual(result.result(), 0)
        process.release()
        data.api.CloseHandle.assert_called_once_with(123)

    def test_pipe_close_during_read(self):
        api = Mock()
        api.CreateFileW.return_value = 41
        if os.name != "nt":
            self.enterContext(patch.object(bridge, "os", SimpleNamespace(name="nt")))
        with patch.object(bridge.ctypes, "WinDLL", return_value=api, create=True), \
                patch.object(bridge.WindowsPipe, "verified_process", return_value=42):
            pipe = bridge.WindowsPipe("fixture", "fixture")
        api.CloseHandle.reset_mock()
        def peek(*args):
            pipe.close()
            api.CloseHandle.assert_not_called()
            return 0
        api.PeekNamedPipe.side_effect = peek
        self.assertEqual(pipe.readline(.3), "")
        pipe.close()
        api.CloseHandle.assert_called_once_with(41)
        with self.assertRaises(OSError):
            pipe.write("closed")
