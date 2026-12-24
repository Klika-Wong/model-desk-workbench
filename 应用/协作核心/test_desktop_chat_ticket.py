"""Windows desktop discovery across service shutdown, replacement and restart."""
from http.client import HTTPConnection
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import desktop_chat_bridge as bridge
from v6_server import ServerHandle


def start_desktop(project, port=0):
    handle = ServerHandle(project, hosts_override={}, port=port, desktop_chat=True).start()
    deadline = time.monotonic() + 8
    while not handle.server.started and time.monotonic() < deadline:
        time.sleep(.01)
    if not handle.server.started:
        handle.stop()
        raise RuntimeError("test desktop failed to start")
    return handle


@unittest.skipUnless(os.name == "nt", "desktop discovery uses Windows DPAPI")
class DesktopTicketTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.base)))
        self.project = self.base / "project"
        self.project.mkdir()

    def child(self, name):
        project = self.base / name
        project.mkdir()
        ready = self.base / (name + ".ready")
        proc = subprocess.Popen([sys.executable, "-B", __file__, "--desktop", str(project), str(ready)],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        def stop():
            proc.stdin.close()
            proc.wait(timeout=12)
        self.addCleanup(stop)
        deadline = time.monotonic() + 12
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(.025)
        self.assertTrue(ready.exists(), "test desktop did not publish")
        return proc, project, int(ready.read_text(encoding="ascii"))

    def close_child(self, proc):
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=12), 0)

    def test_old_process_closes_after_new_publication(self):
        first, _, _ = self.child("first")
        second, project, _ = self.child("second")
        current = bridge.ticket_path().read_bytes()
        self.close_child(first)
        self.assertTrue(bridge.ticket_path().read_bytes() == current)
        self.assertEqual(bridge.request(project, "state", {})["phase"], "offline")
        self.close_child(second)
        self.assertFalse(bridge.ticket_path().exists())

    def test_crashed_owner_port_reused_without_connecting(self):
        child, project, port = self.child("crash")
        child.stdin.write(b"!")
        child.stdin.flush()
        self.assertEqual(child.wait(timeout=8), 23)
        self.assertTrue(bridge.ticket_path().exists())
        with socket.socket() as replacement:
            # The former listener accepted no connections before the forced exit.
            replacement.bind(("127.0.0.1", port))
            replacement.listen()
            with patch.object(HTTPConnection, "connect", side_effect=AssertionError("unexpected TCP connection")):
                with self.assertRaises(ValueError):
                    bridge.request(project, "state", {})
        fresh = start_desktop(project, port)
        try:
            self.assertEqual(bridge.request(project, "state", {})["phase"], "offline")
        finally:
            fresh.stop()
        self.assertFalse(bridge.ticket_path().exists())

    def test_publish_cannot_interleave_with_old_owners_unlink(self):
        old = bridge.publish(12345, secrets.token_hex(32))
        entered, release, writer_started = Event(), Event(), Event()
        path = bridge.ticket_path()
        unlink = Path.unlink
        def pause_unlink(current, *args, **kwargs):
            if current == path:
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test did not release revoke")
            return unlink(current, *args, **kwargs)
        lock = bridge._workbench_file_lock
        def observed_lock(*args):
            if entered.is_set():
                writer_started.set()
            return lock(*args)
        def publish_new():
            return bridge.publish(23456, secrets.token_hex(32))
        with ThreadPoolExecutor(2) as pool, patch.object(Path, "unlink", pause_unlink), \
                patch.object(bridge, "_workbench_file_lock", observed_lock):
            retiring = pool.submit(bridge.revoke, old)
            try:
                self.assertTrue(entered.wait(4))
                publishing = pool.submit(publish_new)
                self.assertTrue(writer_started.wait(4))
            finally:
                release.set()
            retiring.result(timeout=6)
            current = publishing.result(timeout=6)
        bridge.revoke(old)
        self.assertTrue(path.is_file())
        bridge.revoke(current)
        self.assertFalse(path.exists())

    def test_quit_with_request_still_draining_revokes_before_stop_returns(self):
        handle = start_desktop(self.project)
        entered, release = Event(), Event()
        service = handle.app.state.service
        dispatch = service.dispatch
        def slow_read(*args):
            entered.set()
            if not release.wait(15):
                raise RuntimeError("test did not release request")
            return dispatch(*args)
        def read_runs():
            conn = HTTPConnection("127.0.0.1", handle.port, timeout=15)
            try:
                conn.request("GET", "/api/v6/runs", headers={"X-WB-Nonce": handle.auth_nonce})
                response = conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()
        try:
            with patch.object(service, "dispatch", slow_read), ThreadPoolExecutor(2) as pool:
                pending = pool.submit(read_runs)
                try:
                    self.assertTrue(entered.wait(3))
                    closing = pool.submit(handle.stop)
                    deadline = time.monotonic() + 3
                    while bridge.ticket_path().exists() and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertFalse(bridge.ticket_path().exists(), "ticket retained while service drains")
                    # A live reader used to survive the five-second join and race directory cleanup.
                    with self.assertRaises(TimeoutError):
                        closing.result(timeout=5.25)
                finally:
                    release.set()
                self.assertEqual(pending.result(timeout=5), 200)
                closing.result(timeout=5)
                self.assertFalse(handle.thread.is_alive())
        finally:
            release.set()
            handle.thread.join(8)

    def test_stop_before_startup_cannot_publish_late(self):
        lease = bridge.DesktopPublication(12345, secrets.token_hex(32))
        lease.close()
        with lease:
            self.assertFalse(bridge.ticket_path().exists())

    def test_reused_pid_with_different_creation_time_skips_network(self):
        owner = bridge.publish(12345, secrets.token_hex(32))
        self.addCleanup(bridge.revoke, owner)
        with patch.object(bridge, "_process_birth", return_value="other creation time"), \
                patch.object(HTTPConnection, "connect", side_effect=AssertionError("unexpected connection")):
            with self.assertRaises(ValueError):
                bridge.request(self.project, "state", {})

    def test_same_process_old_ticket_cannot_send_post_to_replacement(self):
        handle = start_desktop(self.project)
        port = handle.port
        old = bridge.ticket_path().read_bytes()
        handle.stop()
        new = start_desktop(self.project, port)
        try:
            # Replay the old on-disk discovery snapshot without changing the current publication.
            original_read = Path.read_bytes
            def read_file(path):
                return old if path == bridge.ticket_path() else original_read(path)
            methods = []
            send = HTTPConnection.request
            def observe(conn, method, *args, **kwargs):
                methods.append(method)
                self.assertEqual(method, "HEAD", "chat sent before proof")
                return send(conn, method, *args, **kwargs)
            with patch.object(Path, "read_bytes", read_file), patch.object(HTTPConnection, "request", observe):
                with self.assertRaises(ValueError):
                    bridge.request(self.project, "state", {})
            self.assertEqual(methods, ["HEAD"])
            self.assertEqual(bridge.request(self.project, "state", {})["phase"], "offline")
        finally:
            new.stop()

    def test_closed_proof_connection_is_never_reopened_for_post(self):
        handle = start_desktop(self.project)
        try:
            read = HTTPConnection.getresponse
            methods = []
            send = HTTPConnection.request
            def close_after_head(conn):
                response = read(conn)
                conn.close()
                return response
            def observe(conn, method, *args, **kwargs):
                methods.append(method)
                return send(conn, method, *args, **kwargs)
            with patch.object(HTTPConnection, "getresponse", close_after_head), \
                    patch.object(HTTPConnection, "request", observe), self.assertRaises(ValueError):
                bridge.request(self.project, "state", {})
            self.assertEqual(methods, ["HEAD"])
        finally:
            handle.stop()

    def test_legacy_ticket_requires_reopening_before_any_connection(self):
        import win32crypt
        path = bridge.ticket_path()
        path.parent.mkdir()
        legacy = json.dumps([12345, secrets.token_hex(32)]).encode()
        path.write_bytes(win32crypt.CryptProtectData(legacy, None, None, None, None, 1))
        with patch.object(HTTPConnection, "connect", side_effect=AssertionError("unexpected connection")):
            with self.assertRaises(ValueError):
                bridge.request(self.project, "state", {})


if __name__ == "__main__":
    if sys.argv[1:2] == ["--desktop"]:
        service = start_desktop(Path(sys.argv[2]))
        try:
            ready = Path(sys.argv[3])
            staging = ready.with_suffix(".tmp")
            staging.write_text(str(service.port), encoding="ascii")
            staging.replace(ready)
            if sys.stdin.buffer.read(1) == b"!":
                os._exit(23)  # Abrupt exit of the actual publisher; skip finally and lifespan.
        finally:
            service.stop()
    else:
        unittest.main()
