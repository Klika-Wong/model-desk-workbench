"""Windows startup integration using isolated desktop identities and ephemeral ports."""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import workbuddy_gateway as gateway


def worker():
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMainWindow
    import main
    import v6_window
    root = Path(sys.argv[2])
    main.APP_DIR = root
    (root / f"{os.getpid()}.ready").touch()
    deadline = time.monotonic() + 10
    while len(list(root.glob("*.ready"))) < 2:
        if time.monotonic() >= deadline:
            raise RuntimeError("second launcher did not arrive")
        time.sleep(.02)

    class Window(QMainWindow):
        def __init__(self, *args):
            super().__init__()
            (root / f"{os.getpid()}.window").touch()
            QTimer.singleShot(1200, QApplication.instance().quit)

        def activateWindow(self):
            (root / "restored").touch()
            super().activateWindow()

    with patch.object(v6_window, "WorkbenchV6Window", Window):
        return main.main(lambda: (root / f"{os.getpid()}.services").touch())


class LauncherTest(unittest.TestCase):
    def test_exited_gateway_without_owner_is_reported(self):
        identity = "Local\\WorkbenchTest-" + uuid.uuid4().hex
        with subprocess.Popen([sys.executable, "-c", "pass"]) as process:
            process.wait(5)
            with patch.object(gateway, "_event_prefix", return_value=identity), patch.object(gateway, "_desktop_process", process):
                self.assertTrue(gateway.desktop_gateway_notice())
                started = time.monotonic()
                self.assertTrue(gateway.wait_for_gateway_binding(process, timeout=1))
                self.assertLess(time.monotonic() - started, .5)

    def test_failed_attempt_cannot_use_other_instances_binding(self):
        identity = "Local\\WorkbenchTest-" + uuid.uuid4().hex
        if os.name == "nt":
            import win32event
            event = win32event.CreateEvent(None, True, True, identity + "-bound")
            self.addCleanup(event.Close)
        else:
            # Simulate an existing owner's event. The failed process is real.
            self.enterContext(patch.object(gateway, "gateway_binding_exists", return_value=True))
        with subprocess.Popen([sys.executable, "-c", "raise SystemExit(2)"]) as process:
            process.wait(5)
            with patch.object(gateway, "_event_prefix", return_value=identity):
                self.assertIn("占用", gateway.wait_for_gateway_binding(process))

    def test_two_desktop_entries_restore_one_window(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = [sys.executable, "-B", __file__, "window", directory]
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            with subprocess.Popen(args, env=env) as first, subprocess.Popen(args, env=env) as second:
                for process in (first, second):
                    self.assertEqual(process.wait(timeout=25), 0)
            self.assertEqual(len(list(root.glob("*.window"))), 1)
            self.assertEqual(len(list(root.glob("*.services"))), 1)
            self.assertTrue((root / "restored").exists())

    def test_foreign_owner_and_concurrent_gateway_starts(self):
        identity = "Local\\WorkbenchTest-" + uuid.uuid4().hex
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = occupied.getsockname()[1]
            args = [sys.executable, "-B", __file__, "gateway", identity, str(port)]
            with patch.object(gateway, "_event_prefix", return_value=identity), subprocess.Popen(args) as refused:
                self.assertIn("占用", gateway.wait_for_gateway_binding(refused))
                self.assertEqual(refused.wait(8), 2)
            occupied.settimeout(.1)
            with self.assertRaises(socket.timeout):
                occupied.accept()
        with patch.object(gateway, "_event_prefix", return_value=identity), patch.object(gateway, "PORT", port):
            workers = [subprocess.Popen(args) for _ in range(2)]
            try:
                for process in workers:
                    self.assertEqual(gateway.wait_for_gateway_binding(process), "")
                deadline = time.monotonic() + 4
                while all(p.poll() is None for p in workers) and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertCountEqual([p.poll() for p in workers], [None, 0])
                self.assertEqual(gateway.stop_desktop_gateway(), "")
            finally:
                for process in workers:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(8)


if __name__ == "__main__":
    if sys.argv[1:2] == ["window"]:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "桌面程序"))
        raise SystemExit(worker())
    if sys.argv[1:2] == ["gateway"]:
        with patch.object(gateway, "_event_prefix", return_value=sys.argv[2]), patch.object(gateway, "PORT", int(sys.argv[3])), patch.object(gateway, "relay_key"), patch("first_use.network", return_value={"gateway": True}):
            gateway.serve()
    else:
        unittest.main()
