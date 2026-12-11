import http.server
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import compatible_endpoint
import first_use
import network_monitor
import workbuddy_gateway as gateway
from starlette.testclient import TestClient

class LocalRoutesTest(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=folder))
        self.enterContext(patch.object(network_monitor,"_last_proxy",None))
        self.enterContext(patch.dict(os.environ,WORKBENCH_WORKBUDDY_BASE_URL=""))

    def server(self,handler):
        server=http.server.ThreadingHTTPServer(("127.0.0.1",0),handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def test_connect_failure_reasons_and_recent_history(self):
        class Proxy(http.server.BaseHTTPRequestHandler):
            status=407
            def do_CONNECT(self):
                self.send_response(self.status); self.end_headers()
            def log_message(self,*args):pass
        port=self.server(Proxy)
        first_use.save_network("local",port,False)
        self.assertEqual(network_monitor.snapshot()["proxy"],"listening")
        self.assertEqual(network_monitor.check_upstream(),dict(reason="proxy_auth",status=407))
        Proxy.status=502
        self.assertEqual(network_monitor.check_upstream(),dict(reason="upstream_failure",status=502))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            first_use.save_network("local",sock.getsockname()[1],False)
            self.assertEqual(network_monitor.snapshot()["proxy"],"port_unreachable")
        self.assertEqual([e["reason"] for e in network_monitor.recent()][:3],["port_unreachable","upstream_failure","proxy_auth"])

    def test_compatible_messages_without_magpie(self):
        from secrets import token_hex
        key=token_hex(16)
        seen=[]
        class Upstream(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path,self.headers.get("x-api-key")==key))
                self.send_response(200);self.end_headers();self.wfile.write(b'{"data":[]}')
            def log_message(self,*args):pass
        port=self.server(Upstream)
        first_use.save_network("local",7897,True)
        state=compatible_endpoint.save("local",port,key)
        self.assertEqual(state,dict(kind="local",port=port,authenticated=True))
        self.assertNotIn(key,(first_use.settings_dir()/"compatible-endpoint.json").read_text())
        with patch.object(gateway,"relay_key",return_value="fixture"),patch("magpie_offline.require_listener",side_effect=AssertionError):
            with TestClient(gateway.app,base_url=gateway.BASE) as client:
                response=client.get("/v1/models",headers={"x-api-key":"fixture"})
                self.assertEqual((response.status_code,response.json()),(200,{"data":[]}))
        self.assertEqual(seen,[("/v1/models",True)])
        with self.assertRaises(ValueError):compatible_endpoint.save("local",7897)

