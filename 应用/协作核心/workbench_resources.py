"""Read-only Windows and macOS memory samples for the current workbench and its descendants.

All sizes are MiB. Working sets can count shared pages more than once. Private
bytes measure private commit, not exclusive physical RAM. No command line, path,
process name or PID is retained in a response. Sampling never controls processes.
"""
from collections import defaultdict, deque
import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime, timezone
import os
import sys
import threading
import time


_MIB = 1 << 20
_GROUPS = ("host", "renderer", "qt_other", "executors", "other")
_PRESSURES = ("normal", "elevated", "high", "critical")
_PROFILES = {"balanced": (3000, 1), "economy": (5000, 2), "constrained": (10000, 4)}


class _MemoryStatus(ct.Structure):
    _fields_ = [("length", wt.DWORD), ("load", wt.DWORD)] + [
        (name, ct.c_uint64) for name in ("total", "available", "page", "page_free",
                                        "virtual", "virtual_free", "extra")]


class _ProcessEntry(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("usage", wt.DWORD), ("pid", wt.DWORD),
                ("heap", ct.c_size_t), ("module", wt.DWORD), ("threads", wt.DWORD),
                ("parent", wt.DWORD), ("priority", wt.LONG), ("flags", wt.DWORD),
                ("image", wt.WCHAR * 260)]


class _ProcessCounters(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("faults", wt.DWORD)] + [
        (name, ct.c_size_t) for name in ("peak", "resident", "peak_paged", "paged",
                                        "peak_nonpaged", "nonpaged", "commit", "peak_commit", "private")]


class _Windows:
    def __init__(self):
        kernel = ct.WinDLL("kernel32", use_last_error=True)

        def bind(name, result, *args):
            fn = getattr(kernel, name)
            fn.argtypes, fn.restype = args, result
            return fn

        self.status = bind("GlobalMemoryStatusEx", wt.BOOL, ct.POINTER(_MemoryStatus))
        self.capture = bind("CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)
        self.first = bind("Process32FirstW", wt.BOOL, wt.HANDLE, ct.POINTER(_ProcessEntry))
        self.next = bind("Process32NextW", wt.BOOL, wt.HANDLE, ct.POINTER(_ProcessEntry))
        self.open = bind("OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
        self.close = bind("CloseHandle", wt.BOOL, wt.HANDLE)
        self.times = bind("GetProcessTimes", wt.BOOL, wt.HANDLE, *([ct.POINTER(ct.c_uint64)] * 4))
        self.now = bind("GetSystemTimeAsFileTime", None, ct.POINTER(ct.c_uint64))
        self.memory = bind("K32GetProcessMemoryInfo", wt.BOOL, wt.HANDLE,
                           ct.POINTER(_ProcessCounters), wt.DWORD)

    def physical(self):
        data = _MemoryStatus(length=ct.sizeof(_MemoryStatus))
        if not self.status(ct.byref(data)):
            raise OSError("memory status unavailable")
        return data.total / _MIB, data.available / _MIB

    def children(self):
        # A PID born after this cutoff cannot belong to the captured tree.
        cutoff = ct.c_uint64()
        self.now(ct.byref(cutoff))
        handle = self.capture(0x2, 0)  # TH32CS_SNAPPROCESS
        if handle in (None, ct.c_void_p(-1).value):
            raise OSError("process inventory unavailable")
        children = defaultdict(list)
        try:
            item = _ProcessEntry(size=ct.sizeof(_ProcessEntry))
            ok = self.first(handle, ct.byref(item))
            while ok:
                # Runners often use a generic Node or Python image. Only tag
                # executor roots from live objects registered by the host.
                category = "qt_other" if item.image.casefold() == "qtwebengineprocess.exe" else "other"
                children[item.parent].append((item.pid, category))
                ok = self.next(handle, ct.byref(item))
            if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                raise OSError("incomplete process inventory")
            return cutoff.value, children
        finally:
            self.close(handle)

    def process(self, pid):
        handle = self.open(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise OSError("process unavailable")
        try:
            born, ended, kernel, user = (ct.c_uint64() for _ in range(4))
            data = _ProcessCounters(size=ct.sizeof(_ProcessCounters))
            if (not self.times(handle, born, ended, kernel, user) or ended.value
                    or not self.memory(handle, data, data.size)):
                raise OSError("process sample unavailable")
            return born.value, data.resident, data.private
        finally:
            self.close(handle)


class _Darwin:
    """Sample resident memory only. macOS has no Windows private commit counter."""

    def __init__(self, root):
        import psutil
        self.ps = psutil
        self.root = root

    def physical(self):
        try:
            info = self.ps.virtual_memory()
        except self.ps.Error as exc:
            raise OSError("memory status unavailable") from exc
        return info.total / _MIB, info.available / _MIB

    def children(self):
        cutoff = time.time()
        children = defaultdict(list)
        try:
            for child in self.ps.Process(self.root).children(recursive=True):
                try:
                    kind = "qt_other" if child.name().startswith("QtWebEngineProc") else "other"
                    children[child.ppid()].append((child.pid, kind))
                except self.ps.NoSuchProcess:
                    continue
        except self.ps.Error as exc:
            raise OSError("process inventory unavailable") from exc
        return cutoff, children

    def process(self, pid):
        try:
            process = self.ps.Process(pid)
            with process.oneshot():
                born, resident = process.create_time(), process.memory_info().rss
            if not process.is_running():
                raise OSError("process exited during sampling")
        except self.ps.Error as exc:
            raise OSError("process sample unavailable") from exc
        return born, resident, None


def _pids(values):
    return {pid for pid in values if type(pid) is int and 0 < pid <= 0xffffffff}


class ResourceMonitor:
    """One shared sampler per desktop. Only bind PIDs from the owning host.

    Qt helpers share one executable, so only a renderer PID supplied by the
    Qt page is tagged as a renderer. Bindings do not extend the process tree.
    """
    def __init__(self, root_pid=None, *, renderer_pids=(), executor_pids=(), _probe=None,
                 _clock=time.monotonic):
        self._root = os.getpid() if root_pid is None else root_pid
        if not _pids([self._root]):
            raise ValueError("invalid host PID")
        self._born = None
        self._renderers = _pids(renderer_pids)
        self._executors = _pids(executor_pids)
        self._probe = _probe
        if self._probe is None and os.name == "nt":
            try:
                self._probe = _Windows()
            except (AttributeError, OSError):
                pass
        if self._probe is None and sys.platform == "darwin":
            try:
                self._probe = _Darwin(self._root)
            except (ImportError, OSError):
                pass
        self._clock = _clock
        self._lock = threading.Lock()
        self._tree_lock = threading.Lock()
        self._system = self._tree = None
        self._system_at = self._tree_at = float("-inf")
        self._level = self._cool = 0
        self._measured_pressure = 'unknown'
        self._profile = "economy"

    def set_renderer_pids(self, pids):
        with self._lock:
            self._renderers = _pids(pids)

    def set_executor_pids(self, pids):
        with self._lock:
            self._executors = _pids(pids)

    def _refresh(self, now):
        if now - self._system_at < _PROFILES[self._profile][0] / 1000:
            return
        self._system_at = now
        try:
            total, free = self._probe.physical() if self._probe else (0, 0)
        except OSError:
            total, free = 0, 0
        if not 0 <= free <= total or total <= 0:
            self._cool = 0
            self._measured_pressure = 'unknown'
            self._system = dict(pressure="unknown", total_mb=None, available_mb=None, used_percent=None)
            return  # keep prior profile when readings are missing
        # Reserve a floor on small devices and bound the threshold on large hosts.
        limits = (max(3072, min(total * .20, 6144)), max(2048, min(total * .10, 4096)),
                  max(1024, min(total * .05, 2048)))
        level = sum(free < limit for limit in limits)
        self._measured_pressure = _PRESSURES[level]
        if level >= self._level:
            self._level, self._cool = level, 0
        elif free >= limits[self._level - 1] * 1.15:
            self._cool += 1
            if self._cool >= 2:
                self._level, self._cool = level, 0
        else:
            self._cool = 0
        self._profile = ("constrained" if self._level >= 2 else
                         "economy" if self._level or total <= 8192 else "balanced")
        self._system = dict(pressure=_PRESSURES[self._level], total_mb=round(total, 1),
                            available_mb=round(free, 1), used_percent=round((1 - free / total) * 100, 1))

    def standby_pressure(self):
        """Last physical reading, before profile hysteresis. Standby debounces it separately."""
        with self._lock:
            self._refresh(self._clock())
            return self._measured_pressure

    def policy(self):
        """Cheap system-only read. Repeated requests never advance hysteresis."""
        with self._lock:
            self._refresh(self._clock())
            return self._policy()

    def _policy(self):
        interval, multiplier = _PROFILES[self._profile]
        return dict(profile=self._profile, pressure=self._system["pressure"],
                    poll_multiplier=multiplier, sample_interval_ms=interval)

    def _collect(self, renderers, executors):
        groups = {name: dict(count=0, working_set_mb=0, private_mb=0) for name in _GROUPS}
        unreadable = 0
        try:
            cutoff, children = self._probe.children() if self._probe else (0, {})
        except OSError:
            cutoff, children = None, {}
        todo = deque([(self._root, "host", 0)])
        seen = set()
        while todo:
            pid, group, parent_born = todo.popleft()
            if pid in seen or not pid:
                continue
            seen.add(pid)
            try:
                if not self._probe:
                    raise OSError("unsupported platform")
                born, working, private = self._probe.process(pid)
            except OSError:
                unreadable += 1
                continue  # cannot establish ancestry beyond this process
            if (born < parent_born or (cutoff is not None and born > cutoff)
                    or (pid == self._root and self._born is not None and born != self._born)):
                unreadable += 1
                continue
            if pid == self._root:
                self._born = born
            elif pid in renderers and group == "qt_other":
                group = "renderer"
            elif pid in executors:
                group = "executors"
            row = groups[group]
            row["count"] += 1
            row["working_set_mb"] += working / _MIB
            if private is not None:
                row["private_mb"] += private / _MIB
            for child, kind in children.get(pid, ()):
                todo.append((child, "executors" if group == "executors" else kind, born))
        result = dict(process_count=sum(g["count"] for g in groups.values()),
                      unreadable_count=unreadable, partial=bool(unreadable or cutoff is None),
                      sampled_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      tree_mb=round(sum(g["working_set_mb"] for g in groups.values()), 1),
                      private_mb=round(sum(g["private_mb"] for g in groups.values()), 1))
        for row in groups.values():
            for key in ("working_set_mb", "private_mb"):
                row[key] = round(row[key], 1)
        if sys.platform == "darwin" and (self._probe is None or isinstance(self._probe, _Darwin)):
            result.update(partial=True, private_mb=None)
            for row in groups.values():
                row["private_mb"] = None
            if not result["process_count"]:
                result["tree_mb"] = None
                for row in groups.values():
                    row["working_set_mb"] = None
        return result, groups

    def snapshot(self):
        # Sampling a large tree must not block the cheap policy path or Qt signals.
        with self._tree_lock:
            with self._lock:
                now = self._clock()
                self._refresh(now)
                policy, system = self._policy(), self._system
                renderers, executors = self._renderers, self._executors
            if now - self._tree_at >= policy["sample_interval_ms"] / 1000:
                self._tree = self._collect(renderers, executors)
                self._tree_at = now
            data, groups = self._tree
            return {**system, **policy, **data,
                    "partial": data["partial"] or policy["pressure"] == "unknown",
                    "groups": {name: row.copy() for name, row in groups.items()}}
