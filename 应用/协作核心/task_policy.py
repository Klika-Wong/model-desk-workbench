"""V6 execution boundary. Policies belong to the run, never to model output."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath
import os
import threading

# Default, minimum and maximum. Old records use the same defaults.
LIMITS = {"memory_mb": (4096, 64, 32768), "cpu_percent": (75, 1, 100),
          "processes": (64, 1, 256), "seconds": (1800, 1, 1800),
          "output_kib": (16384, 16, 65536)}
_active = ContextVar("v6_attempt", default=None)
TOOL_LABELS = {"command_execution": "运行命令", "bash": "运行命令",
               "file_change": "编辑文件", "edit": "编辑文件", "write": "编辑文件",
               "apply_patch": "编辑文件", "read": "读取文件", "glob": "查找文件",
               "grep": "检索内容", "web_search": "搜索资料", "websearch": "搜索资料",
               "mcp_tool_call": "调用连接器"}
INTERNAL = frozenset({".git", ".workbench", ".workbench-connector", ".workbench-memory",
                      ".workbench-family", ".workbench-shared-pool"})


def policy(raw):
    if not isinstance(raw, dict) or set(raw) - LIMITS.keys() - {"read_only", "explicit_inputs", "process_isolation"}:
        raise ValueError("执行策略包含未知字段")
    values = {"read_only": raw.get("read_only", False)}
    if type(values["read_only"]) is not bool:
        raise ValueError("只读选项须为布尔值")
    if "explicit_inputs" in raw:
        if type(raw["explicit_inputs"]) is not bool:
            raise ValueError("仅使用指定资料须为布尔值")
        values["explicit_inputs"] = raw["explicit_inputs"]
    if "process_isolation" in raw:
        if type(raw["process_isolation"]) is not bool:
            raise ValueError("进程隔离须为布尔值")
        if raw["process_isolation"]:
            values.update(process_isolation=True, read_only=True, explicit_inputs=True)
    for key, (default, low, high) in LIMITS.items():
        value = raw.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"执行预算 {key} 须为 {low}–{high} 的整数")
        values[key] = value
    return values


def task_root(project, run, *, executing=False, allow_missing=False):
    import worktree_runner as trees
    project = trees._validate_dir(project)
    raw = run.get("worktree_path")
    if not raw:
        if executing and (run.get("isolate_worktree") or run.get("worktree_closed")):
            raise ValueError("任务缺少可用的隔离工作区")
        return project
    if not run.get("isolate_worktree"):
        if Path(raw) != project or run.get("worktree_branch"):
            raise ValueError("任务执行目录不存在或不属于本项目")
        return project
    rid = run["run_id"]
    if not isinstance(rid, str) or not trees._SAFE_ID.fullmatch(rid):
        raise ValueError("无效的任务目录标识")
    expected = project / ".workbench" / "worktrees" / rid
    branch = "wb-task/" + rid
    if Path(raw) != expected or run.get("worktree_branch") != branch:
        raise ValueError("隔离工作区与任务标识不符")
    if not expected.is_dir():
        if allow_missing:
            return None
        raise ValueError("隔离工作区不存在，请先恢复原目录")
    if (trees._validate_dir(expected) != expected
            or not trees._registered_task_worktree(project, expected, branch, allow_locked=True)):
        raise ValueError("工作区未登记到该任务")
    return expected


def internal_path(name):
    return any(p.rstrip(" .").casefold() in INTERNAL for p in PureWindowsPath(name).parts)


def artifact(root, name):
    from v6_store import safe_relative
    if (not isinstance(name, str) or not name.strip() or not PureWindowsPath(name).parts
            or ":" in name or internal_path(name) or any(p.endswith((" ", ".")) for p in PureWindowsPath(name).parts)):
        raise ValueError("请选择项目内的普通产物文件，不能使用内部目录或特殊文件名")
    path = safe_relative(root, name)
    if internal_path(path.resolve().relative_to(Path(root).resolve())):
        raise ValueError("任务不能访问内部目录")
    if path.is_file() and path.stat().st_nlink > 1:
        raise ValueError("不允许将多重硬链接文件用作任务产物")
    return path


def apply_limits(job, info, values):
    """Configure the existing suspended Windows Job, before any user code runs."""
    import ctypes
    from ctypes import wintypes
    import win32job
    basic = info["BasicLimitInformation"]
    basic["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_JOB_MEMORY | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    basic["ActiveProcessLimit"] = values["processes"]
    info["JobMemoryLimit"] = values["memory_mb"] * 1024 * 1024

    class CpuRate(ctypes.Structure):
        _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]
    cpu = CpuRate(1 | 4, 100 * values["cpu_percent"])
    configure = ctypes.WinDLL("kernel32", use_last_error=True).SetInformationJobObject
    configure.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    configure.restype = wintypes.BOOL
    if not configure(int(job), 15, ctypes.byref(cpu), ctypes.sizeof(cpu)):
        raise ctypes.WinError(ctypes.get_last_error())
    applied = CpuRate()
    query = ctypes.WinDLL("kernel32", use_last_error=True).QueryInformationJobObject
    query.argtypes = [*configure.argtypes, ctypes.POINTER(wintypes.DWORD)]
    query.restype = wintypes.BOOL
    if not query(int(job), 15, ctypes.byref(applied), ctypes.sizeof(applied), None):
        raise ctypes.WinError(ctypes.get_last_error())
    if applied.rate != cpu.rate or applied.flags & cpu.flags != cpu.flags:
        raise RuntimeError("未能设置任务 CPU 限额")
    return applied.rate // 100


class Attempt:
    """Collect only numeric limits, process outcomes and normalized tool categories."""
    def __init__(self, values, cwd):
        self.values = values
        self.cwd = Path(cwd)
        self.processes = []
        self.reason = ""
        self.remaining = values["output_kib"] * 1024
        self.tools = []
        self.pending_tools = {}
        self.lock = threading.Lock()
        self.finished = threading.Event()

    def observe(self, host, event):
        # Never store an argument, path, project name, generated text or arbitrary tool name.
        kind = event.get("type")
        if host in ("claude", "gemini"):
            if event.get("parent_tool_use_id") or event.get("error"):
                return
            if host == "claude":
                message = event.get("message")
                if not isinstance(message, dict) or kind not in ("assistant", "user"):
                    return
                parts = message.get("content")
                if not isinstance(parts, list):
                    return
            else:
                parts = [event]
            for part in parts:
                if not isinstance(part, dict):
                    continue
                op = part.get("type")
                ident = (part.get("tool_id") if host == "gemini" else
                         part.get("id" if op == "tool_use" else "tool_use_id"))
                if not isinstance(ident, str) or not 1 <= len(ident) <= 160:
                    continue
                if op == "tool_use" and (host == "gemini" or kind == "assistant"):
                    name = part.get("name" if host == "claude" else "tool_name")
                    if not isinstance(name, str):
                        continue
                    key = {"read_file":"read","write_file":"write","replace":"edit","run_shell_command":"bash",
                           "search_file_content":"grep","google_web_search":"web_search"}.get(name, name.lower())
                    label = TOOL_LABELS.get(key)
                    if label and len(self.pending_tools) < 64:
                        self.pending_tools[ident] = label
                elif op == "tool_result" and (host == "gemini" or kind == "user"):
                    label = self.pending_tools.pop(ident, None)
                    if label and not part.get("is_error") and not part.get("error") and (
                            host == "claude" or part.get("status") == "success"):
                        self._record_tool(label)
            return
        if host == "codex" and kind == "item.completed":
            item = event.get("item") or {}
            key = item.get("type")
        elif host == "opencode" and kind in ("tool", "tool_use"):
            item = event.get("part") or {}
            status = (item.get("state") or {}).get("status")
            if status != "completed":
                return
            key = item.get("tool")
        else:
            return
        if item.get("status") in ("failed", "error") or item.get("exit_code") not in (None, 0):
            return
        label = TOOL_LABELS.get(key) if isinstance(key, str) else None
        self._record_tool(label)

    def _record_tool(self, label):
        if label and len(self.tools) <= 8 and (not self.tools or label != self.tools[-1]):
            self.tools.append(label)  # A ninth distinct step makes the sample ineligible.

    def consume(self, line):
        with self.lock:
            self.remaining -= len(line.encode("utf-8", "replace"))
            if self.remaining < 0:
                self.reason = "output_limit"
                return False
            return True

    @contextmanager
    def bind(self):
        token = _active.set(self)
        try:
            yield
        finally:
            _active.reset(token)
            self.finished.set()
            if os.name == "nt":
                for proc in self.processes:
                    proc.stop_windows_tree()

    def finish(self, result, cancelled, *, terminal=False):
        details = [p.task_stats for p in self.processes]
        if details:
            result["execution_stats"] = details
        if 2 <= len(self.tools) <= 8 and result.get("ok") and not self.reason:
            result["tool_steps"] = self.tools.copy()
        if cancelled:
            return
        for row in details:
            code = row.get("exit_code")
            if row.get("low_memory"):
                self.reason = "low_memory"
            elif row.get("timeout"):
                self.reason = "timeout"
            elif code is not None and code & 0x80000000:
                self.reason = f"0x{code & 0xffffffff:08X}"
            elif code and row.get("peak_bytes", 0) >= self.values["memory_mb"] * 1024 * 1024:
                self.reason = "memory_pressure"
        if self.reason:
            reason = {"low_memory": "系统内存持续不足，已停止本次任务进程组", "timeout": "执行时间达到上限", "output_limit": "执行端输出达到上限",
                      "memory_pressure": "进程异常退出，内存峰值达到预算"}.get(self.reason, "执行端异常退出 " + self.reason)
            notice = "。请检查命令已产生的更改，终端可继续使用。" if terminal else "，请核对已有产物后恢复，未自动重试。"
            result.update(ok=False, result_unknown=True, isolation_error=reason + notice)


def active_attempt():
    return _active.get()
