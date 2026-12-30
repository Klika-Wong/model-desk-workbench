"""Host resources and the installed DeepSeek Harness desktop startup preference."""
import ctypes
from ctypes import wintypes
from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from first_use import settings_dir, write_json

LOCK = threading.RLock()
_previous = None
_sample = None
_sample_time = 0.0
NAME = "DeepSeek Harness"


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_ulonglong) for name in
        ("physical", "free", "page", "free_page", "virtual", "free_virtual", "extended")]


def resources():
    global _previous, _sample, _sample_time
    with LOCK:
        now = time.monotonic()
        if _sample is not None and now - _sample_time < 1:
            return _sample
        cpu = total = used = None
        if os.name == "nt":
            kernel = ctypes.windll.kernel32
            idle, system, user = (ctypes.c_ulonglong() for _ in range(3))
            if kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
                ticks = system.value + user.value
                if _previous and ticks > _previous[0]:
                    cpu = round(max(0, min(100, 100 * (1 - (idle.value-_previous[1])/(ticks-_previous[0])))), 1)
                _previous = (ticks, idle.value)
            mem = MemoryStatus()
            mem.length = ctypes.sizeof(mem)
            if kernel.GlobalMemoryStatusEx(ctypes.byref(mem)):
                total, used = mem.physical, mem.physical - mem.free
        elif sys.platform == "darwin":
            try:
                import psutil
            except (ImportError, OSError):
                pass
            else:
                try:
                    mem = psutil.virtual_memory()
                    total, used = mem.total, mem.total - mem.available
                    sample = psutil.cpu_times()
                    ticks = sum(sample)
                    if _previous and ticks > _previous[0]:
                        busy = 1 - (sample.idle - _previous[1]) / (ticks - _previous[0])
                        cpu = round(max(0, min(100, busy * 100)), 1)
                    _previous = (ticks, sample.idle)
                except (OSError, psutil.Error):
                    _previous = None
        from network_monitor import snapshot
        _sample_time, _sample = now, dict(cpu_percent=cpu, memory_total=total, memory_used=used, **snapshot())
        return _sample


@lru_cache(maxsize=1)
def installed_harness():
    if os.name != "nt":
        return None
    import winreg
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as base:
                    for index in range(winreg.QueryInfoKey(base)[0]):
                        try:
                            with winreg.OpenKey(base, winreg.EnumKey(base, index)) as app:
                                if winreg.QueryValueEx(app, "DisplayName")[0] != NAME:
                                    continue
                                path = Path(winreg.QueryValueEx(app, "InstallLocation")[0]) / (NAME + ".exe")
                                if path.is_absolute() and path.is_file():
                                    return path
                        except OSError:
                            continue
            except OSError:
                continue
    return None


def harness_enabled():
    try:
        return json.loads((settings_dir()/"harness-startup.json").read_text(encoding="utf8"))["enabled"] is True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, TypeError, KeyError):
        return False


def harness_running():
    if not installed_harness():
        return False
    import pywintypes
    import win32ts
    try:
        rows = win32ts.WTSEnumerateProcesses(win32ts.WTS_CURRENT_SERVER_HANDLE, 1, 0)
    except pywintypes.error as exc:
        raise OSError("无法读取 Harness 进程状态") from exc
    return any((name or "").casefold() == (NAME + ".exe").casefold() for _, _, name, _ in rows)


def start_harness():
    path = installed_harness()
    if path and harness_enabled() and not harness_running():
        subprocess.Popen([str(path)], cwd=path.parent, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def harness_state(enabled=None):
    with LOCK:
        if enabled is not None:
            if type(enabled) is not bool:
                raise ValueError("启动选项无效")
            write_json(settings_dir()/"harness-startup.json", dict(enabled=enabled))
        return dict(installed=bool(installed_harness()), enabled=harness_enabled(), running=harness_running())
