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
    def test_slow_stream_does_not_block_sibling_and_ack_follows_write(self):
        import threading
        slow_release = threading.Event()
        slow_started = threading.Event()
        fast_done = threading.Event()
        relay = Mock()
        def ack(**frame):
            if frame == dict(id=2, received=True):
                fast_done.set()
        relay.send.side_effect = ack
        slow, fast = [GoogleStream(relay, ident, "www.googleapis.com:443") for ident in (1, 2)]
        def slow_write(_):
            slow_started.set()
            slow_release.wait(5)
        for stream in (slow, fast):
            stream.hello = None
            stream.socket = Mock()
            self.addCleanup(stream.close)
        slow.socket.sendall.side_effect = slow_write
        try:
            slow.enqueue(b"one")
            self.assertTrue(slow_started.wait(2))
            fast.enqueue(b"two")
            self.assertTrue(fast_done.wait(2))
            relay.send.assert_called_once_with(id=2, received=True)
        finally:
            slow_release.set()

    def test_listener_preserves_connect_head_and_waits_for_drain(self):
        import shutil
        import subprocess
        from pathlib import Path
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required for the listener")
        script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const server = new EventEmitter(), input = new EventEmitter(), output = new EventEmitter();
const frames = [];
output.write = line => { frames.push(JSON.parse(line)); return true; };
server.listen = () => {};
const modules = { 'node:http': { createServer: () => server },
  'node:readline': { createInterface: () => input } };
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {
  require: name => modules[name], process: {stdout: output}, Buffer,
});
const line = msg => input.emit('line', JSON.stringify(msg));
input.emit('line', 'incomplete');
const key = require('node:crypto').randomUUID();
line({ key });
const socket = new EventEmitter();
let paused = false;
Object.assign(socket, {
  pause() { paused = true; }, resume() { paused = false; }, setTimeout() {},
  write() { return false; }, destroy() { assert.fail('healthy stream destroyed'); },
});
const head = Buffer.alloc(32768, 91);
server.emit('connect', {url:'www.googleapis.com:443',
  headers:{'proxy-authorization':'Basic '+Buffer.from('workbench:'+key).toString('base64')}}, socket, head);
const id = frames.shift().id;
assert.equal(frames.length, 0);
line({id,ok:true});
assert.equal(paused, true);
assert.equal(frames.length, 1);
line({id,received:true});
assert.deepEqual(Buffer.concat(frames.splice(0).map(f=>Buffer.from(f.data,'base64'))), head);
line({id,received:true});
assert.equal(paused, false);
line({id,data:Buffer.from('fixture').toString('base64')});
assert.equal(frames.length, 0);
socket.emit('drain');
assert.deepEqual(frames, [{id,drained:true}]);
"""
        subprocess.run([node, "-e", script, str(Path(__file__).with_name("scoped_proxy_listener.cjs"))],
                       check=True, timeout=10, capture_output=True)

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
