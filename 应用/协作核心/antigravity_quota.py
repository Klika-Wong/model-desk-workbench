"""Read the running Windows Antigravity App's account quota summary."""
from datetime import datetime, timezone
import ctypes
import http.client
import json
import math
import os
from pathlib import Path
import socket
import struct
import subprocess


def _loopback_listeners():
    size = ctypes.c_ulong()
    table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    table(None, ctypes.byref(size), False, socket.AF_INET, 3, 0)
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value)
        status = table(buf, ctypes.byref(size), False, socket.AF_INET, 3, 0)
        if status == 122:  # The table grew between calls.
            continue
        if status:
            raise OSError(status)
        listeners = {}
        count, = struct.unpack_from("<I", buf)
        for i in range(count):
            _, addr, port, _, _, pid = struct.unpack_from("<6I", buf, 4 + i * 24)
            if addr == 0x0100007F:
                listeners[socket.ntohs(port & 0xffff)] = pid
        return listeners
    raise OSError("listener table unavailable")


def _quota_groups(payload):
    result = []
    for group in payload["response"]["groups"]:
        name = group.get("displayName") or group.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        row = {"name": name, "5h": None, "weekly": None}
        for bucket in group.get("buckets", []):
            window = bucket.get("window")
            fraction = bucket.get("remainingFraction", bucket.get("remaining_fraction"))
            if (window in ("5h", "weekly") and not bucket.get("disabled")
                    and type(fraction) in (float, int) and math.isfinite(fraction)
                    and 0 <= fraction <= 1):
                row[window] = round(100 * fraction, 2)
        result.append(row)
    if not any(row["5h"] is not None or row["weekly"] is not None for row in result):
        raise ValueError("no quota windows")
    return result


def _desktop_quota():
    unavailable = {"groups": [], "refreshed_at": None, "error": "请打开已登录的 Antigravity 桌面端，再刷新额度。"}
    if os.name != "nt":
        return unavailable
    import win32api
    import win32process
    import pywintypes
    from win32com.shell import shell, shellcon

    expected = (Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0))
                / "Programs/antigravity/resources/bin/language_server.exe")
    daemon = Path.home() / ".gemini/antigravity/daemon"
    try:
        listeners = _loopback_listeners()
        registrations = sorted(daemon.glob("hub_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return unavailable
    for path in registrations:
        try:
            port = int(path.stem.removeprefix("hub_"))
            if port not in listeners:
                continue
            reg = json.loads(path.read_bytes())
            pid = listeners[port]
            if reg["pid"] != pid or reg["httpPort"] != port:
                continue
            handle = win32api.OpenProcess(0x1000, False, pid)
            try:
                if Path(win32process.GetModuleFileNameEx(handle, 0)) != expected:
                    continue
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
                try:
                    conn.connect()
                    if _loopback_listeners().get(port) != pid:
                        continue
                    conn.request("POST", "/exa.language_server_pb.LanguageServerService/RetrieveUserQuotaSummary",
                                 body=b"{}", headers={"Content-Type": "application/json",
                                 "Connect-Protocol-Version": "1", "X-Codeium-Csrf-Token": reg["csrfToken"]})
                    response = conn.getresponse()
                    if response.status != 200:
                        raise ValueError("quota unavailable")
                    raw = response.read(262145)
                    if len(raw) > 262144:
                        raise ValueError("quota response too large")
                    groups = _quota_groups(json.loads(raw))
                finally:
                    conn.close()
            finally:
                handle.Close()
            return {"groups": groups, "refreshed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "error": None}
        except (ValueError, OSError, KeyError, TypeError, AttributeError, http.client.HTTPException, pywintypes.error):
            unavailable["error"] = "未取得账号额度，请在 Antigravity 中确认用量面板可打开后重试。"
    return unavailable


def read_quota():
    desktop = _desktop_quota()
    if desktop["groups"]:
        return dict(desktop, source="desktop")
    from antigravity_acp import check_personal_route, executable
    try:
        check_personal_route()
        from first_use import proxy_env
        result = subprocess.run([executable(), "usage", "--json"], capture_output=True, env=proxy_env(),
                                check=True, timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout)["command"]["data"]
        groups = _quota_groups({"response": data})
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return dict(desktop, source=None)
    return dict(groups=groups, refreshed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                source="cli", error=None)
