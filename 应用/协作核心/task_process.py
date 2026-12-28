"""Lifetime ownership for CLI processes launched by this workbench."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
import signal
import subprocess
import threading
import time
import weakref


_executors = weakref.WeakSet()
_executors_lock = threading.Lock()


def live_executor_pids():
    """Return only live CLI and gateway roots launched by this host."""
    with _executors_lock:
        processes = tuple(_executors)
    pids = set()
    for proc in processes:
        try:
            if proc.poll() is None:
                pids.add(proc.pid)
        except OSError:
            continue  # The process can disappear while sampling.
    return pids


def _resume_initial_thread(pid):
    # Popen retains the process handle but closes the primary thread handle.
    # A CREATE_SUSPENDED process has not run user code or created worker threads.
    import ctypes
    from ctypes import wintypes as w
    import win32api
    import win32process

    class ThreadEntry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("tid", w.DWORD),
                    ("owner", w.DWORD), ("priority", w.LONG), ("delta", w.LONG),
                    ("flags", w.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = [w.DWORD, w.DWORD]
    snapshot.restype = w.HANDLE
    handle = snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        first, next_thread = kernel.Thread32First, kernel.Thread32Next
        for fn in (first, next_thread):
            fn.argtypes = [w.HANDLE, ctypes.POINTER(ThreadEntry)]
            fn.restype = w.BOOL
        entry = ThreadEntry()
        entry.size = ctypes.sizeof(entry)
        found = first(handle, ctypes.byref(entry))
        while found:
            if entry.owner == pid:
                thread = win32api.OpenThread(0x0002, False, entry.tid)  # THREAD_SUSPEND_RESUME
                try:
                    win32process.ResumeThread(thread)
                finally:
                    thread.Close()
                return
            entry.size = ctypes.sizeof(entry)
            found = next_thread(handle, ctypes.byref(entry))
        raise OSError("Cannot locate the suspended CLI thread")
    finally:
        win32api.CloseHandle(handle)


def _stop_job_members(job):
    import win32api
    import win32event
    import win32job

    # ActiveProcesses may become zero while terminating members still hold
    # their working directories. Keep process handles across termination.
    with ExitStack() as handles:
        members = []
        for pid in win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList):
            try:
                handle = win32api.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
            except win32api.error as exc:
                if exc.winerror == 87:  # Process already exited.
                    continue
                raise
            handles.callback(handle.Close)
            if win32job.IsProcessInJob(handle, job):
                members.append(handle)
        win32job.TerminateJobObject(job, 1)
        deadline = time.monotonic() + 3
        for handle in members:
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if win32event.WaitForSingleObject(handle, remaining_ms) != win32event.WAIT_OBJECT_0:
                raise TimeoutError("仍有任务子进程正在退出")
        while win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
            if time.monotonic() >= deadline:
                raise TimeoutError("仍有任务子进程正在退出")
            time.sleep(.01)


class TaskProcess(subprocess.Popen):
    """On Windows assign the suspended CLI and its descendants to a private job."""
    def __init__(self, args, *, task_attempt=None, **kwargs):
        self.task_attempt = task_attempt
        if os.name != "nt":
            super().__init__(args, **kwargs)
            with _executors_lock:
                _executors.add(self)
            return
        import win32job
        if task_attempt is not None:
            import memory_guard
            memory_guard.admit()
        job = win32job.CreateJobObject(None, "")
        started = False
        try:
            info_class = win32job.JobObjectExtendedLimitInformation
            info = win32job.QueryInformationJobObject(job, info_class)
            info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if task_attempt is not None:
                from task_policy import apply_limits
                cpu_percent = apply_limits(job, info, task_attempt.values)
            win32job.SetInformationJobObject(job, info_class, info)
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x00000004  # CREATE_SUSPENDED
            super().__init__(args, **kwargs)
            started = True
            win32job.AssignProcessToJobObject(job, int(self._handle))
            self.task_stats = {"pid": self.pid}
            if task_attempt is not None:
                applied = win32job.QueryInformationJobObject(job, info_class)
                self.task_stats.update(cpu_percent=cpu_percent, memory_mb=applied["JobMemoryLimit"] // (1024*1024),
                                       processes=applied["BasicLimitInformation"]["ActiveProcessLimit"])
                if any(self.task_stats[k] != task_attempt.values[k] for k in ("memory_mb", "processes")):
                    raise RuntimeError("任务限额未生效，未启动执行端")
            _resume_initial_thread(self.pid)
            # Descendants may still hold pipes even after their parent exits.
            # Waiting here is independent of communicate() and stream readers.
            def reap():
                try:
                    try:
                        if task_attempt is not None:
                            memory_guard.supervise(self, task_attempt.values["seconds"])
                        else:
                            self.wait()
                    except subprocess.TimeoutExpired:
                        self.task_stats["timeout"] = True
                        self.kill()
                        self.wait(timeout=5)
                    self.task_stats["exit_code"] = self.returncode
                    if task_attempt is not None:
                        peak = win32job.QueryInformationJobObject(job, info_class)["PeakJobMemoryUsed"]
                        self.task_stats["peak_bytes"] = peak
                    # TerminateJobObject is asynchronous. Wait for descendants
                    # before reporting explicit stop complete to worktree cleanup.
                    accounting = win32job.JobObjectBasicAccountingInformation
                    if win32job.QueryInformationJobObject(job, accounting)["ActiveProcesses"]:
                        _stop_job_members(job)
                except Exception as exc:
                    self._reap_error = exc
                finally:
                    job.Close()
            self._reap_error = None
            self._reaper = threading.Thread(target=reap, daemon=True)
            self._reaper.start()
            if task_attempt is not None:
                task_attempt.processes.append(self)
        except BaseException:
            job.Close()
            if started:
                self.kill()
                self.wait(timeout=5)
                for stream in (self.stdin, self.stdout, self.stderr):
                    if stream is not None:
                        stream.close()
            raise
        with _executors_lock:
            _executors.add(self)

    def stop_windows_tree(self):
        if self.poll() is None:
            self.kill()
        self.wait(timeout=5)
        self._reaper.join(5)
        if self._reaper.is_alive():
            raise TimeoutError("CLI process tree cleanup timed out")
        if self._reap_error is not None:
            raise RuntimeError("CLI process tree cleanup failed") from self._reap_error


class TaskCancelled(RuntimeError):
    """The caller stopped a buffered CLI invocation."""


def _communicate_until_stop(proc, data, timeout, cancel_event):
    deadline = None if timeout is None else time.monotonic() + timeout
    # communicate may block writing stdin even before it starts waiting for exit.
    with ThreadPoolExecutor(max_workers=1) as pool:
        io_result = pool.submit(proc.communicate, data)
        try:
            while not io_result.done():
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    raise subprocess.TimeoutExpired(proc.args, timeout)
                if cancel_event.wait(.05 if remaining is None else min(.05, remaining)):
                    raise TaskCancelled("用户取消运行")
            if cancel_event.is_set():
                raise TaskCancelled("用户取消运行")
            return io_result.result()
        except BaseException:
            if os.name == "nt":
                proc.stop_windows_tree()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            raise


def run_task(args, *, input, timeout, capture_output, cancel_event=None, **kwargs):
    """Buffered execution for the same task-owned CLI launch path."""
    if cancel_event is not None:
        if cancel_event.is_set():
            raise TaskCancelled("用户取消运行")
        if os.name != "nt":
            kwargs["start_new_session"] = True
    with TaskProcess(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE if capture_output else None,
                     stderr=subprocess.PIPE if capture_output else None, **kwargs) as proc:
        if cancel_event is not None:
            out, err = _communicate_until_stop(proc, input, timeout, cancel_event)
            # EOF and parent exit can precede job cleanup for children with private pipes.
            if os.name == "nt":
                proc.stop_windows_tree()
            if cancel_event.is_set():
                raise TaskCancelled("用户取消运行")
            return subprocess.CompletedProcess(args, proc.returncode, out, err)
        try:
            out, err = proc.communicate(input, timeout=timeout)
        except BaseException:
            proc.kill()
            proc.communicate()
            raise
        return subprocess.CompletedProcess(args, proc.returncode, out, err)
