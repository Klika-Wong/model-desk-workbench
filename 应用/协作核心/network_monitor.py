"""On-demand local network readings shared by the desktop and its diagnostics page."""
from collections import deque
from contextlib import closing
import sqlite3
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import http.client
import os
import socket
import threading
import time

from first_use import network, settings_dir

_lock = threading.RLock()
_previous = {}
_events = deque(maxlen=30)
_previous_time = 0
_last_proxy = None


def issue(source, reason, status=None):
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    event = dict(at=stamp,source=source,reason=reason,status=status,count=1)
    try:
        path = settings_dir()/"diagnostic-events.sqlite"
        path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(path,timeout=.3)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS errors (id INTEGER PRIMARY KEY,at,source,reason,status,count)")
            db.execute("BEGIN IMMEDIATE")
            last = db.execute("SELECT id,source,reason,status FROM errors ORDER BY id DESC LIMIT 1").fetchone()
            if last and last[1:] == (source,reason,status):
                db.execute("UPDATE errors SET at=?,count=count+1 WHERE id=?",(stamp,last[0]))
            else:
                db.execute("INSERT INTO errors(at,source,reason,status,count) VALUES (?,?,?,?,1)",(stamp,source,reason,status))
                db.execute("DELETE FROM errors WHERE id < (SELECT max(id)-29 FROM errors)")
    except (OSError,sqlite3.Error):
        with _lock:
            _events.appendleft(event)

def recent():
    path = settings_dir()/"diagnostic-events.sqlite"
    rows = list(_events)
    if path.is_file():
        try:
            with closing(sqlite3.connect(path,timeout=.15)) as db:
                db.row_factory = sqlite3.Row
                rows.extend(dict(r) for r in db.execute("SELECT at,source,reason,status,count FROM errors ORDER BY id DESC LIMIT 30"))
        except sqlite3.Error:
            pass
    return sorted(rows,key=lambda r:r["at"],reverse=True)[:30]

def execution_failure(host, text):
    message = str(text).lower()
    for tokens, reason in ((("429","rate limit"),"rate_limit"),(("407","proxy auth"),"proxy_auth"),
                           (("econnrefused","connection refused","10061"),"connection_refused"),
                           (("timeout","timed out","超时"),"upstream_timeout"),
                           (("401","403","unauthorized","forbidden"),"provider_auth"),
                           (("tls","certificate"),"tls_error")):
        if any(token in message for token in tokens):
            issue(host,reason)
            return
    issue(host,"task_failed")


class IfRow(ctypes.Structure):
    _fields_ = ([("name", wintypes.WCHAR * 256)] +
        [(field, wintypes.DWORD) for field in ("index","type","mtu","speed","address_length")] +
        [("address", ctypes.c_ubyte * 8)] +
        [(field, wintypes.DWORD) for field in ("admin","oper","last_change","incoming","unicast_in",
          "multicast_in","discards_in","errors_in","unknown_in","outgoing","unicast_out","multicast_out",
          "discards_out","errors_out","queue","description_length")] + [("description", ctypes.c_ubyte * 256)])


def counters():
    if os.name != "nt":
        return {}
    size = wintypes.ULONG()
    read = ctypes.windll.iphlpapi.GetIfTable
    if read(None, ctypes.byref(size), False) != 122:
        return {}
    buf = ctypes.create_string_buffer(size.value)
    if read(buf, ctypes.byref(size), False):
        return {}
    count = wintypes.DWORD.from_buffer(buf).value
    if 4 + count * ctypes.sizeof(IfRow) > size.value:
        return {}
    rows = (IfRow * count).from_buffer(buf, 4)
    return {r.index:(r.incoming,r.outgoing) for r in rows if r.type in (6,71) and r.oper in (4,5)}


def snapshot():
    global _previous, _previous_time, _last_proxy
    config = network()
    with _lock:
        current, now = counters(), time.monotonic()
        elapsed = now - _previous_time
        common = current.keys() & _previous.keys()
        down = up = None
        if common and 0.1 < elapsed < 12:
            down, up = [round(sum((current[k][i]-_previous[k][i]) % 2**32 for k in common)/elapsed) for i in (0,1)]
        _previous, _previous_time = current, now
        state = config["mode"]
        if state == "local":
            try:
                with socket.create_connection(("127.0.0.1",config["port"]),timeout=.35): pass
                state = "listening"
            except OSError:
                state = "port_unreachable"
                if _last_proxy != (config["port"],state):
                    issue("proxy",state)
        _last_proxy = (config["port"],state)
        return dict(download=down, upload=up, proxy=state, port=config["port"], events=recent())


def check_upstream():
    config = network()
    if config["mode"] != "local":
        raise ValueError("请先选择本地代理")
    status = None
    reason = "port_unreachable"
    try:
        with socket.create_connection(("127.0.0.1", config["port"]),timeout=2) as sock:
            reason = "proxy_protocol"
            sock.settimeout(4)
            sock.sendall(b"CONNECT www.gstatic.com:443 HTTP/1.1\r\nHost: www.gstatic.com:443\r\n\r\n")
            response = http.client.HTTPResponse(sock)
            response.begin()
            status = response.status
            reason = ("tunnel_ok" if 200<=status<300 else "proxy_auth" if status==407 else
                      "upstream_failure" if status>=500 else "proxy_denied")
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc,TimeoutError) and reason != "port_unreachable":
            reason = "upstream_timeout"
    if reason != "tunnel_ok":
        issue("proxy",reason,status)
    return dict(reason=reason,status=status)

