"""Checks at the trusted boundary between the scoped listener and the user's HTTP proxy."""
import io
import json
import ssl
import unittest
from unittest.mock import Mock, patch

from scoped_google_relay import GoogleRelay, GoogleStream, local_proxy_available, upstream_port


def client_hello(host):
    ctx = ssl.create_default_context()
    outgoing = ssl.MemoryBIO()
    client = ctx.wrap_bio(ssl.MemoryBIO(), outgoing, server_hostname=host)
    try:
        client.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return outgoing.read()


class RelayTests(unittest.TestCase):
    def test_only_configured_local_http_proxy(self):
        self.assertEqual(upstream_port({"HTTPS_PROXY": "http://localhost:12920"}), 12920)
        for url in ("", "http://example.org:443", "http://127.0.0.1:7897/path",
                    "http://user@127.0.0.1:7897", "http://127.0.0.1:bad"):
            with self.subTest(url=url):
                self.assertFalse(local_proxy_available({"HTTPS_PROXY": url}))

    def test_unknown_destination_rejected_before_connect(self):
        out = io.BytesIO()
        relay = GoogleRelay(1, out)
        with patch("socket.create_connection") as network:
            relay.open(1, "example.invalid:443")
            relay.open(2, "daily-cloudcode-pa.googleapis.com:8443")
            network.assert_not_called()
        self.assertEqual([json.loads(f) for f in out.getvalue().splitlines()],
                         [{"id": 1, "deny": True}, {"id": 2, "deny": True}])

    def test_fragmented_google_hello_passes_verbatim(self):
        host = "daily-cloudcode-pa.googleapis.com"
        stream = GoogleStream(None, 1, host + ":443")
        stream.socket = Mock()
        hello = client_hello(host)
        stream.write(hello[:7])
        stream.socket.sendall.assert_not_called()
        stream.write(hello[7:])
        stream.socket.sendall.assert_called_once_with(hello)

    def test_wrong_server_name_and_plain_http_are_closed(self):
        for data in (client_hello("example.org"), b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n"):
            stream = GoogleStream(None, 1, "www.googleapis.com:443")
            stream.socket = Mock()
            stream.write(data)
            self.assertTrue(stream.closed)
            stream.socket.sendall.assert_not_called()
