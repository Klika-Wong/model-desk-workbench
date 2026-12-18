"""Ephemeral local relay: the project listener has its original token and no loopback exemption."""
import base64
import binascii
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import queue
import re
import secrets
import socket
import ssl
import threading
from urllib.parse import urlsplit

DESTINATIONS = frozenset(host + ":443" for host in (
    "daily-cloudcode-pa.googleapis.com", "cloudcode-pa.googleapis.com",
    "www.googleapis.com", "oauth2.googleapis.com",
))
MAX_FRAME = 32768
MAX_STREAMS = 24


def upstream_endpoint(env):
    url = urlsplit(env.get("HTTPS_PROXY", ""))
    if (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1")
            or url.username is not None or url.password is not None
            or url.query or url.fragment or url.path not in ("", "/") or not url.port):
        raise ValueError("请在线路设置中选择本机 HTTP 代理后再连接。")
    return url.hostname, url.port


def upstream_port(env):
    return upstream_endpoint(env)[1]


def local_proxy_available(env):
    try:
        upstream_port(env)
        return True
    except ValueError:
        return False


def node_runtime(env):
    # Never search a checkout-relative entry or the current directory.
    for entry in env.get("PATH", "").split(os.pathsep):
        directory = Path(entry.strip('"'))
        if directory.is_absolute() and (directory / "node.exe").is_file():
            return str(directory / "node.exe")
    raise ValueError("本地中转需要 Node.js。请安装 Node.js 并重新打开工作台。")


def verified_hello(data, host):
    """Use the platform TLS parser to bind CONNECT authority to ClientHello SNI."""
    names = []
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.set_servername_callback(lambda _socket, name, _ctx: names.append(name))
    source = ssl.MemoryBIO()
    connection = ctx.wrap_bio(source, ssl.MemoryBIO(), server_side=True)
    source.write(data)
    try:
        connection.do_handshake()
    except ssl.SSLWantReadError:
        return None if not names else names == [host]
    except ssl.SSLError:
        return names == [host]
    return names == [host]


class GoogleRelay:
    def __init__(self, port, writer, host="127.0.0.1"):
        self.host = host
        self.port = port
        self.writer = writer
        self.output_lock = threading.Lock()
        self.lock = threading.Lock()
        self.streams = {}
        self.closed = False

    def send(self, **message):
        with self.output_lock:
            if not self.closed:
                self.writer.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
                self.writer.flush()

    def close_stream(self, ident):
        with self.lock:
            stream = self.streams.pop(ident, None)
        if stream:
            stream.close()

    def stop(self):
        with self.lock:
            self.closed = True
            streams = list(self.streams.values())
            self.streams.clear()
        for stream in streams:
            stream.close()

    def open(self, ident, target):
        with self.lock:
            if self.closed or ident in self.streams:
                return
            permitted = target in DESTINATIONS and len(self.streams) < MAX_STREAMS
            if permitted:
                stream = GoogleStream(self, ident, target)
                self.streams[ident] = stream
        if permitted:
            threading.Thread(target=stream.run, daemon=True).start()
        else:
            self.send(id=ident, deny=True)

    def read(self, source):
        try:
            while line := source.readline(MAX_FRAME):
                if not line.endswith(b"\n"):
                    break
                msg = json.loads(line)
                ident = msg.get("id")
                if type(ident) is not int or ident < 1:
                    break
                if isinstance(msg.get("open"), str):
                    self.open(ident, msg["open"])
                elif msg.get("close"):
                    self.close_stream(ident)
                elif msg.get("drained") is True:
                    with self.lock:
                        stream = self.streams.get(ident)
                    if stream:
                        stream.drained.set()
                elif isinstance(msg.get("data"), str):
                    with self.lock:
                        stream = self.streams.get(ident)
                    if stream:
                        stream.enqueue(base64.b64decode(msg["data"], validate=True))
        except (OSError, ValueError, TypeError, AttributeError, binascii.Error):
            pass
        finally:
            self.stop()


class GoogleStream:
    def __init__(self, relay, ident, target):
        self.relay, self.ident, self.target = relay, ident, target
        self.socket = None
        self.lock = threading.Lock()
        self.closed = False
        self.hello = bytearray()
        self.drained = threading.Event()
        self._outbound = queue.Queue(maxsize=1)
        self._writer_started = False

    def close(self):
        with self.lock:
            self.closed = True
            sock = self.socket
            self.drained.set()
        try:
            self._outbound.put_nowait(None)
        except queue.Full:
            pass
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def enqueue(self, data):
        with self.lock:
            if self.closed:
                return
            if not self._writer_started:
                self._writer_started = True
                threading.Thread(target=self._drain_outbound, daemon=True).start()
        try:
            self._outbound.put_nowait(data)
        except queue.Full:
            self.close()

    def _drain_outbound(self):
        while True:
            chunk = self._outbound.get()
            if chunk is None:
                return
            self.write(chunk)
            with self.lock:
                if self.closed:
                    return
            self.relay.send(id=self.ident, received=True)

    def write(self, data):
        if not data or len(data) > 16384:
            self.close()
            return
        with self.lock:
            if self.closed:
                return
            if self.hello is not None:
                self.hello.extend(data)
                if len(self.hello) > 65536:
                    should_close = True
                    payload = None
                else:
                    valid = verified_hello(self.hello, self.target.split(":")[0])
                    if valid is None:
                        return
                    if not valid:
                        should_close = True
                        payload = None
                    else:
                        should_close = False
                        payload = bytes(self.hello)
                        self.hello = None
            else:
                should_close = False
                payload = data
            sock = self.socket
        if should_close:
            self.close()
            return
        try:
            if sock and payload:
                sock.sendall(payload)
        except OSError:
            self.close()

    def _connect_upstream(self):
        host = getattr(self.relay, "host", "127.0.0.1")
        candidates = ("127.0.0.1", "::1") if host == "localhost" else (host,)
        last_error = None
        for candidate in candidates:
            try:
                return socket.create_connection((candidate, self.relay.port), timeout=8)
            except OSError as exc:
                last_error = exc
        raise last_error or OSError("upstream proxy unreachable")

    def run(self):
        try:
            with self._connect_upstream() as sock:
                with self.lock:
                    if self.closed:
                        return
                    self.socket = sock
                sock.settimeout(120)
                target = self.target
                sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("ascii"))
                with sock.makefile("rb") as response:
                    status = response.readline(4096)
                    if not re.match(rb"HTTP/1\.[01] 200(?: |\r)", status):
                        return
                    size = len(status)
                    while size < 8192:
                        header = response.readline(8192 - size)
                        if header == b"\r\n":
                            break
                        if not header:
                            return
                        size += len(header)
                    else:
                        return
                    self.relay.send(id=self.ident, ok=True)
                    while block := response.read1(16384):
                        with self.lock:
                            if self.closed:
                                return
                            self.drained.clear()
                        self.relay.send(id=self.ident, data=base64.b64encode(block).decode("ascii"))
                        if not self.drained.wait(120):
                            return
        except (OSError, ValueError):
            pass
        finally:
            self.relay.close_stream(self.ident)
            try:
                self.relay.send(id=self.ident, end=True)
            except (OSError, ValueError):
                pass


@contextmanager
def local_google_relay(sid, cwd, home, run_child):
    import msvcrt
    host, port = upstream_endpoint(os.environ)
    node = node_runtime(os.environ)
    script = Path(__file__).with_name("scoped_proxy_listener.cjs").read_text("utf-8-sig")
    with ExitStack() as stack:
        def channel():
            read, write = os.pipe()
            return (stack.enter_context(os.fdopen(read, "rb")),
                    stack.enter_context(os.fdopen(write, "wb", buffering=0)))
        child_in, output = channel()
        source, child_out = channel()
        err = stack.enter_context(open(os.devnull, "wb"))
        streams = [child_in, child_out, err]
        for stream in streams:
            os.set_inheritable(stream.fileno(), True)
        handles = [msvcrt.get_osfhandle(s.fileno()) for s in streams]
        ready = queue.Queue(1)
        def close_child_handles(_pid=None):
            for stream in streams:
                stream.close()

        def launch():
            try:
                run_child(sid, cwd, [node, "--jitless", "-e", script], home, handles,
                          on_verified=close_child_handles)
            except OSError:
                pass  # Closing the child handles wakes the readiness reader.
            finally:
                close_child_handles()
        worker = threading.Thread(target=launch, daemon=True)
        worker.start()
        relay = GoogleRelay(port, output, host=host)
        def listen():
            try:
                first = json.loads(source.readline(128))
                listen_port = first["port"]
                if type(listen_port) != int or not 0 < listen_port < 65536:
                    raise ValueError()
                ready.put(listen_port)
            except (KeyError, ValueError, OSError):
                ready.put(None)
                return
            relay.read(source)
        reader = threading.Thread(target=listen, daemon=True)
        key = secrets.token_urlsafe(24)
        try:
            reader.start()
            relay.send(key=key)
            try:
                listen_port = ready.get(timeout=10)
            except queue.Empty:
                listen_port = None
            if not listen_port:
                raise ValueError("工作树内的本地中转启动失败。")
            yield f"http://workbench:{key}@127.0.0.1:{listen_port}"
        finally:
            relay.stop()
            output.close()
            worker.join(3)
            reader.join(2)
