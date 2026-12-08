"""Local desktop diagnostics. Only sanitized states leave this module."""
import ctypes
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import sqlite3
import socket
import tomllib
from urllib.parse import urlsplit
from email.utils import parsedate_to_datetime
import time
from contextlib import closing, contextmanager


def preference():
    root = os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share"
    return Path(root) / "PersonalWorkbench" / "connection-check.enabled"


def set_enabled(enabled):
    flag = preference()
    if enabled:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch(exist_ok=True)
    else:
        flag.unlink(missing_ok=True)


def codex_limits(now=None, *, errors=None):
    now = int(time.time() if now is None else now)
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    logs = sorted(home.glob("logs_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not logs:
        return 0, f"未找到本机日志 · {home}"
    db = logs[0]
    # Read response metadata from the HTTP client only. Tool and chat text can quote errors.
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5)) as conn:
        query = """SELECT ts, substr(feedback_log_body, instr(lower(feedback_log_body),'retry-after'), 64),
                          substr(feedback_log_body, instr(lower(feedback_log_body),'request-id'), 64)
                   FROM logs WHERE ts >= ? AND ts <= ? AND target='codex_http_client::client'
                   AND instr(feedback_log_body,'429 Too Many Requests') > 0
                   AND instr(feedback_log_body,'chatgpt.com/backend-api/codex/responses') > 0
                   ORDER BY ts DESC"""
        rows = conn.execute(query, (now - 86400, now))
        last = None
        deadline = 0
        fallback = False
        seen = set()
        for ts, header, request_header in rows:
            if last is None:
                last = ts
            value = re.search(r"retry-after[^a-z0-9]{1,15}(\d{1,10})\b", header or "", re.I)
            if value:
                until = ts + int(value[1])
                estimated = False
            else:
                date = re.search(r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} [A-Za-z]{3} \d{4} [\d:]{8} GMT", header or "")
                until = int(parsedate_to_datetime(date[0]).timestamp()) if date else ts + 30
                estimated = date is None
            if errors is not None and len(errors) < 20:
                match = re.match(r"(?i)request-id[^a-z0-9]{1,15}([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b",
                                 request_header or "")
                request_id = match[1] if match else ""
                key = request_id or (ts, until)
                if key not in seen:
                    seen.add(key)
                    wait = "本机退避" if estimated else "服务端要求等待"
                    details = f"{wait} {max(0, until-ts)} 秒。可重试时间 {datetime.fromtimestamp(until):%m-%d %H:%M:%S}。"
                    if request_id:
                        details += f"\n请求 ID　{request_id}"
                    errors.append((ts, "Codex · HTTP 429 请求受限", details))
            if until > deadline:
                deadline, fallback = until, estimated
    if deadline > now:
        kind = "本机退避" if fallback else "服务端等待"
        return deadline, f"HTTP 429 · {kind} · {datetime.fromtimestamp(deadline):%H:%M:%S} 后可重试"
    if last:
        return 0, f"最近一次 429 为 {datetime.fromtimestamp(last):%m-%d %H:%M:%S}，当前无已知等待窗口"
    return 0, "过去 24 小时未发现 Codex Responses 的 429"


def guard_codex():
    if not preference().is_file():
        return
    try:
        deadline, message = codex_limits()
    except (OSError, sqlite3.Error):
        return
    if deadline:
        raise RuntimeError("中台暂缓本次 Codex 调用：" + message)


def proxy_status():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as settings:
        try:
            enabled = winreg.QueryValueEx(settings, "ProxyEnable")[0]
        except FileNotFoundError:
            enabled = False
        if not enabled:
            return "未启用手动系统代理（自动配置需单独核对）"
        raw = winreg.QueryValueEx(settings, "ProxyServer")[0]
    mappings = dict(piece.split("=", 1) for piece in raw.split(";") if "=" in piece)
    address = mappings.get("https") or mappings.get("http") or (raw if not mappings else "")
    if not address:
        return "未发现 HTTPS/HTTP 代理地址"
    endpoint = urlsplit(address if "://" in address else "//" + address)
    host, port = endpoint.hostname, endpoint.port
    if not host or not port:
        return "代理地址未明确指定主机和端口"
    label = f"{host}:{port}"
    if host in ("localhost", "127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=.5):
                pass
            label += " · 本地端口可连接"
        except OSError:
            label += " · 本地端口连接失败"
    config = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    if config.is_file():
        with config.open("rb") as stream:
            features = tomllib.loads(stream.read().decode("utf-8-sig")).get("features", {})
        flag = features.get("respect_system_proxy")
        label += " · Codex 系统代理" + {True:"已启用", False:"已关闭", None:"未显式配置"}.get(flag, "未知")
    return label


def dot_status():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return "未找到桌面日志目录"
    root = Path(local)
    roots = [root / "Codex/Logs"]
    roots.extend((root / "Packages").glob("OpenAI.Codex_*/LocalCache/Local/Codex/Logs"))
    day = datetime.now(timezone.utc).strftime("%Y/%m/%d")
    # Logs are UTC dated. Include yesterday across the midnight boundary.
    yesterday = datetime.fromtimestamp(time.time() - 86400, timezone.utc).strftime("%Y/%m/%d")
    paths = [p for base in roots for d in (day, yesterday) for p in (base / d).glob("*.log")]
    latest = ("", "近期未发现执行器连接记录")
    for p in sorted(paths, key=lambda item: item.stat().st_mtime, reverse=True)[:12]:
        with p.open("rb") as stream:
            stream.seek(max(0, p.stat().st_size - 128 * 1024))
            for raw in stream:
                if b"[tpp-local-executor]" not in raw:
                    continue
                if b"connected to rendezvous" in raw or re.search(rb"connectedMs=[1-9]\d*", raw):
                    state = "已连接"
                elif b"rendezvous unavailable" in raw or b"executor exited" in raw:
                    state = "连接不可用"
                else:
                    continue
                stamp = raw[:24].decode("ascii", "ignore")
                if stamp > latest[0]:
                    latest = stamp, state
    if not latest[0]:
        return latest[1]
    observed = datetime.fromisoformat(latest[0]).astimezone()
    return f"最近记录 {observed:%m-%d %H:%M:%S} · {latest[1]}"


def antigravity_status():
    import winreg
    import win32api
    import win32gui
    import win32process

    candidates = []
    windows = []
    def inspect(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
            return
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            with closing_handle(pid) as handle:
                exe = Path(win32process.GetModuleFileNameEx(handle, 0))
        except (OSError, win32api.error):
            return
        if exe.name.casefold() == "antigravity.exe":
            candidates.append(exe)
            windows.append(bool(ctypes.windll.user32.IsHungAppWindow(hwnd)))

    @contextmanager
    def closing_handle(pid):
        handle = win32api.OpenProcess(0x0410, False, pid)
        try:
            yield handle
        finally:
            handle.Close()

    win32gui.EnumWindows(inspect, None)
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\Antigravity.exe") as key:
                candidates.append(Path(os.path.expandvars(winreg.QueryValueEx(key, "")[0]).strip('"')))
        except OSError:
            pass
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall") as uninstall:
                for index in range(winreg.QueryInfoKey(uninstall)[0]):
                    try:
                        with winreg.OpenKey(uninstall, winreg.EnumKey(uninstall, index)) as item:
                            if "antigravity" in winreg.QueryValueEx(item, "DisplayName")[0].casefold():
                                location = winreg.QueryValueEx(item, "InstallLocation")[0]
                                if location:
                                    candidates.append(Path(os.path.expandvars(location)) / "Antigravity.exe")
                    except OSError:
                        continue
        except OSError:
            pass
    found = shutil.which("Antigravity.exe")
    if found:
        candidates.append(Path(found))
    for variable, subdir in (("LOCALAPPDATA","Programs"), ("ProgramFiles",""), ("ProgramFiles(x86)","")):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / subdir / "Antigravity/Antigravity.exe")
    exe = next((p for p in candidates if p.is_file()), None)
    if not exe:
        return None, "未找到桌面程序；请核对本机安装位置"
    if windows:
        return exe, "窗口无响应" if all(windows) else "桌面窗口有响应"
    return exe, "已安装，未发现可见窗口"


def snapshot():
    errors = []
    result = {"errors": errors}
    for name, probe in (("codex", lambda: codex_limits(errors=errors)), ("dot", dot_status), ("proxy", proxy_status), ("agy", antigravity_status)):
        try:
            result[name] = probe()
        except Exception as exc:
            message = f"本次检测不可用（{type(exc).__name__}）"
            result[name] = (0, message) if name == "codex" else (None, message) if name == "agy" else message
    return result
