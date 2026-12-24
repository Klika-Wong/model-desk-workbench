import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient
import workbuddy_gateway as gateway


class GatewayTest(unittest.TestCase):
    def test_desktop_owner_exit_releases_child_listener(self):
        import socket
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from textwrap import dedent
        if os.name != "nt":
            self.skipTest("Windows job ownership")
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory) / "listener.py"
            fixture.write_text(dedent("""
                import socket, sys, time
                from pathlib import Path
                listener = socket.socket()
                listener.bind(('127.0.0.1', 0))
                listener.listen()
                Path(__file__).with_suffix('.port').write_text(str(listener.getsockname()[1]))
                time.sleep(25)
            """), encoding="utf8")
            owner_script = dedent("""
                import sys, time, os
                from pathlib import Path
                import workbuddy_gateway as gateway
                gateway.__file__ = sys.argv[1]
                gateway.start_desktop_gateway()
                ready = Path(sys.argv[1]).with_suffix('.port')
                for _ in range(100):
                    if ready.exists() and ready.read_text().isdigit(): break
                    time.sleep(.05)
                else: raise RuntimeError('listener failed to start')
                print(ready.read_text(), flush=True)
                if sys.argv[2] == 'normal':
                    gateway.stop_desktop_gateway(owned_only=True)
                    gateway.stop_desktop_gateway(owned_only=True)
                else:
                    os._exit(0)
            """)
            for mode in ("normal", "crash"):
                with self.subTest(mode=mode):
                    fixture.with_suffix(".port").unlink(missing_ok=True)
                    owner = subprocess.run([sys.executable, "-c", owner_script, str(fixture), mode],
                                           cwd=Path(gateway.__file__).parent, capture_output=True,
                                           text=True, check=True, timeout=12)
                    import time
                    port = int(owner.stdout.strip())
                    for _ in range(50):
                        with socket.socket() as probe:
                            if probe.connect_ex(("127.0.0.1", port)) != 0:
                                break
                        time.sleep(.02)
                    else:
                        self.fail("owned listener survived desktop exit")

    def test_prebound_gateway_port_has_one_owner_and_can_be_reused(self):
        import socket
        with patch.object(gateway, "PORT", 0), gateway._bind_gateway_socket() as owner:
            port = owner.getsockname()[1]
            with patch.object(gateway, "PORT", port):
                self.assertIsNone(gateway._bind_gateway_socket())
        with patch.object(gateway, "PORT", port), gateway._bind_gateway_socket() as reopened:
            self.assertEqual(reopened.getsockname(), ("127.0.0.1", port))

    def test_slow_stream_and_truncated_response(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import ExitStack
        import socket
        import time
        import secrets
        import httpx
        import uvicorn

        entered, release = threading.Event(), threading.Event()
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                truncated = "broken" in self.path
                self.send_header("Content-Length","12" if truncated else "1")
                self.end_headers()
                if "slow" in self.path:
                    entered.set()
                    release.wait(6)
                self.wfile.write(b"x")

        origin = ThreadingHTTPServer(("127.0.0.1",0), Upstream)
        upstream_thread = threading.Thread(target=origin.serve_forever,daemon=True)
        upstream_thread.start()
        with ExitStack() as stack:
            stack.callback(upstream_thread.join,3)
            stack.callback(origin.server_close)
            stack.callback(origin.shutdown)
            listener = stack.enter_context(socket.socket())
            listener.bind(("127.0.0.1",0))
            port = listener.getsockname()[1]
            key = secrets.token_urlsafe()
            stack.enter_context(patch.object(gateway,"PORT",port))
            stack.enter_context(patch.object(gateway,"relay_key",return_value=key))
            stack.enter_context(patch("first_use.gateway_disabled",return_value=False))
            stack.enter_context(patch("compatible_endpoint.local_key",return_value=key))
            issue = stack.enter_context(patch("network_monitor.issue"))
            stack.enter_context(patch.object(gateway,"upstream",return_value=f"http://127.0.0.1:{origin.server_port}"))
            server = uvicorn.Server(uvicorn.Config(gateway.app,log_level="critical",access_log=False))
            worker = threading.Thread(target=server.run,kwargs={"sockets":[listener]},daemon=True)
            worker.start()
            stack.callback(worker.join,5)
            stack.callback(setattr,server,"should_exit",True)
            end = time.monotonic()+5
            while not server.started and time.monotonic()<end:
                time.sleep(.01)
            self.assertTrue(server.started)
            client = stack.enter_context(httpx.Client(base_url=f"http://127.0.0.1:{port}",trust_env=False,
                                                       headers={"x-api-key":key},timeout=5))
            with ThreadPoolExecutor(5) as pool:
                slow = pool.submit(client.get,"/v1/models?slow")
                try:
                    self.assertTrue(entered.wait(3))
                    fast = [pool.submit(client.get,"/v1/models") for _ in range(4)]
                    for request in fast:
                        self.assertEqual(request.result(timeout=2).content,b"x")
                    self.assertFalse(slow.done())
                finally:
                    release.set()
                self.assertEqual(slow.result(timeout=3).content,b"x")
            with self.assertRaises(httpx.RemoteProtocolError):
                client.get("/v1/models?broken")
            self.assertTrue(issue.called)
            self.assertEqual(client.get("/v1/models").content,b"x")



    def test_slow_client_setup_leaves_local_routes_responsive(self):
        from concurrent.futures import ThreadPoolExecutor
        import httpx
        import secrets
        started, release = threading.Event(), threading.Event()
        key = secrets.token_urlsafe()
        constructor = httpx.AsyncClient
        def slow_setup(**kw):
            started.set()
            release.wait(4)
            transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"fixture"))
            return constructor(transport=transport, **kw)
        with TestClient(gateway.app, base_url=gateway.BASE, headers={"x-api-key":key}) as client, \
             patch.object(gateway, "relay_key", return_value=key), patch("first_use.gateway_disabled",return_value=False), \
             patch("compatible_endpoint.local_key",return_value=key), patch.object(gateway,"upstream",return_value="http://127.0.0.1:1"), \
             patch.object(httpx,"AsyncClient",side_effect=slow_setup), patch.object(gateway,"desktop_models",return_value={}), \
             ThreadPoolExecutor(2) as pool:
            slow = pool.submit(client.get,"/v1/models")
            try:
                self.assertTrue(started.wait(2))
                fast = pool.submit(client.get,"/workbuddy/desktop-models")
                self.assertEqual(fast.result(timeout=.8).status_code,200)
                self.assertFalse(slow.done())
            finally:
                release.set()
            self.assertEqual(slow.result(timeout=3).content,b"fixture")


    def test_tools_and_stream(self):
        self.enterContext(patch("first_use.gateway_disabled",return_value=False))
        captured = []

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                captured.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'event: message_stop\ndata: {"type":"message_stop"}\n\n')

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        payload = {"model": "fixture", "max_tokens": 64, "stream": True,
                   "tools": [{"name": "Read", "input_schema": {"type": "object"}}],
                   "messages": [{"role": "assistant", "content": [
                       {"type": "tool_use", "id": "t", "name": "Read", "input": {}}]},
                       {"role": "user", "content": [
                           {"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}]}
        from secrets import token_urlsafe
        key = token_urlsafe()
        with TestClient(gateway.app, base_url=gateway.BASE) as client, patch.object(gateway, "relay_key", return_value=key):
            self.assertEqual(client.get("/v1/models").status_code, 401)
            headers = {"x-api-key": key}
            self.assertEqual(client.get("/v1/models", headers={**headers, "origin": "https://example.org"}).status_code, 403)
            with patch.dict(os.environ, WORKBENCH_WORKBUDDY_BASE_URL="https://example.invalid"):
                self.assertEqual(client.get("/v1/models", headers=headers).headers["x-workbench-state"], "offline_policy")
            with (patch.object(gateway, "upstream", return_value=f"http://127.0.0.1:{upstream.server_port}"),
                  patch("compatible_endpoint.local_key", return_value=key), patch.object(gateway, "authorize")):
                for path in ["/v1/messages", "/v1/messages/count_tokens"]:
                    response = client.post(path, json=payload, headers=headers)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(b"event: message_stop", response.content)
                    self.assertEqual(captured[-1], payload)
