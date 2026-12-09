import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient
import workbuddy_gateway as gateway


class GatewayTest(unittest.TestCase):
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
