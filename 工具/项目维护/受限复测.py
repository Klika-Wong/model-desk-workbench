"""Isolated Windows maintenance tests. Use only synthetic fixtures.

Provide a new --out NAME.json and an absolute command. stdout/stderr are local
test evidence, never pass credentials. The process log contains no arguments.
"""
import argparse, ctypes, json, os, subprocess, sys, time
from ctypes import wintypes
from pathlib import Path
import win32api, win32con, win32event, win32job, win32process

import struct
def maintenance_mask():
    fn=ctypes.WinDLL('kernel32',use_last_error=True).GetSystemCpuSetInformation
    length=ctypes.c_ulong()
    fn(None,0,ctypes.byref(length),None,0)
    raw=ctypes.create_string_buffer(length.value)
    if not fn(raw,length,ctypes.byref(length),None,0):
        raise ctypes.WinError(ctypes.get_last_error())
    at=0
    classes={}
    while at+20<=length.value:
        n,kind,ident,group,index,core,cache,numa,eff,flags=struct.unpack_from('<IIIH6B',raw,at)
        if n<20: break
        if kind==0 and group==0 and not (flags & 2):
            classes.setdefault(eff,{}).setdefault(core,index)
        at+=n
    if not classes:raise RuntimeError('No schedulable CPU sets')
    indices=list(classes[min(classes)].values())
    return sum(1 << i for i in indices[:2])

def debuggee_fault(path):
    with path.open("rb") as trace:
        return any(line.strip() == b"CAPTURED_NATIVE_FAULT" or
                   (b"second chance" in line and b"!!!" in line) for line in trace)


parser = argparse.ArgumentParser()
parser.add_argument("--single-core", action="store_true", help="Limit only this maintenance job to one logical processor")
parser.add_argument("--eco", action="store_true", help="Only this job: at most two cores in the lowest efficiency class")
parser.add_argument("--mb", type=int, default=512)
parser.add_argument("--seconds", type=int, default=120)
parser.add_argument("--wait", type=int, default=0, choices=range(121))
parser.add_argument("--cwd", type=Path, help="Use a separate working directory for the test")
parser.add_argument("--out", type=Path, required=True)
parser.add_argument("command", nargs=argparse.REMAINDER)
args = parser.parse_args()
if not args.command or not Path(args.command[0]).is_absolute() or not 64 <= args.mb <= 768 or not 1 <= args.seconds <= 180:
    parser.error("Use an absolute executable, 64..768 MiB and 1..180 seconds")
if args.out.suffix != ".json" or any(args.out.with_suffix(ext).exists() for ext in (".stdout", ".stderr", ".json")):
    parser.error("Use a fresh output name ending in .json")
class Memory(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_ulonglong) for name in
        ("total", "free", "total_page", "free_page", "total_virtual", "free_virtual", "extended")]
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(Memory)]
kernel.GlobalMemoryStatusEx.restype = wintypes.BOOL
def free_mb():
    memory = Memory()
    memory.length = ctypes.sizeof(memory)
    if not kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise ctypes.WinError(ctypes.get_last_error())
    return memory.free // (1024 * 1024), memory.free_page // (1024 * 1024)


# A single high sample during browser/Node startup is not stable admission.
# Reserve the entire job above both floors. Never wait beyond --wait.
deadline = time.monotonic() + args.wait
needed = 3 if args.wait else 1
stable = 0
while True:
    available, commit = free_mb()
    ready = available >= 2560 + args.mb and commit >= 1024 + args.mb
    stable = stable + 1 if ready else 0
    if stable >= needed:
        break
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SystemExit(f"Refusing trial: {available} MiB free, {commit} MiB commit available; "
                         f"need {2560 + args.mb} / {1024 + args.mb} MiB for {needed} sample(s)")
    time.sleep(min(.4, remaining))
job = win32job.CreateJobObject(None, "")
info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
info["BasicLimitInformation"]["LimitFlags"] = (win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
    win32job.JOB_OBJECT_LIMIT_JOB_MEMORY | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS)
info["BasicLimitInformation"]["ActiveProcessLimit"] = 8
mask = maintenance_mask() if args.eco or args.single_core else 0
if args.single_core:
    mask &= -mask
if mask:
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_AFFINITY
    info["BasicLimitInformation"]["Affinity"] = mask
info["JobMemoryLimit"] = args.mb * 1024 * 1024
win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
class CpuRate(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("rate", wintypes.DWORD)]
kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel.SetInformationJobObject.restype = wintypes.BOOL
cpu = CpuRate(1 | 4, 2000)
if not kernel.SetInformationJobObject(int(job), 15, ctypes.byref(cpu), ctypes.sizeof(cpu)):
    raise ctypes.WinError(ctypes.get_last_error())
started = time.monotonic()
process = thread = None
assigned = False
peaks, seen, images = {}, set(), {}
started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
reason = "completed"
args.out.parent.mkdir(parents=True, exist_ok=True)
try:
    with open(os.devnull, "rb") as stdin, args.out.with_suffix(".stdout").open("xb") as stdout, args.out.with_suffix(".stderr").open("xb") as stderr:
        import msvcrt
        handles = [msvcrt.get_osfhandle(f.fileno()) for f in (stdin, stdout, stderr)]
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        si = win32process.STARTUPINFO()
        si.dwFlags = win32con.STARTF_USESTDHANDLES
        si.hStdInput, si.hStdOutput, si.hStdError = handles
        process, thread, pid, _ = win32process.CreateProcess(
            args.command[0], subprocess.list2cmdline(args.command), None, None, True,
            win32con.CREATE_SUSPENDED | win32con.CREATE_NO_WINDOW | 0x4000,
            dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", PYTHONFAULTHANDLER="1"), str((args.cwd or args.out.parent).resolve(strict=True)), si)
        win32job.AssignProcessToJobObject(job, process)
        assigned = True
        applied = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        assert applied["JobMemoryLimit"] == args.mb * 1024 * 1024
        if mask and applied["BasicLimitInformation"]["Affinity"] != mask:
            raise RuntimeError("维护进程组绑定未生效")
        if args.single_core and win32process.GetProcessAffinityMask(process)[0] != mask:
            raise RuntimeError("维护进程未绑定到指定单核")
        seen.add(pid)
        images[pid] = args.command[0]
        win32process.ResumeThread(thread)
        thread.Close()
        thread = None
        min_commit = commit
        minimum = available
        peak_total = 0
        while win32event.WaitForSingleObject(process, 200) != win32event.WAIT_OBJECT_0:
            total = 0
            for child_pid in win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList):
                seen.add(child_pid)
                try:
                    handle = win32api.OpenProcess(0x410, False, child_pid)
                    try:
                        if child_pid not in images:
                            try:
                                images[child_pid] = win32process.GetModuleFileNameEx(handle, 0)
                            except win32api.error:
                                images[child_pid] = None
                        values = win32process.GetProcessMemoryInfo(handle)
                        private = values.get("PrivateUsage", values["PagefileUsage"])
                        peaks[child_pid] = max(peaks.get(child_pid, 0), private)
                        total += private
                    finally:
                        handle.Close()
                except win32api.error:
                    pass
            peak_total = max(peak_total, total)
            free_now, commit_now = free_mb()
            min_commit = min(min_commit, commit_now)
            minimum = min(minimum, free_now)
            if time.monotonic() - started > args.seconds or minimum < 2560 or min_commit < 1024:
                reason = "time_limit" if time.monotonic() - started > args.seconds else "system_memory_guard"
                win32job.TerminateJobObject(job, 9)
                win32event.WaitForSingleObject(process, 5000)
                break
        exit_code = win32process.GetExitCodeProcess(process)
        code = exit_code & 0xffffffff
        if code and reason == "completed":
            reason = "access_violation" if code == 0xC0000005 else "nonzero_exit"
        peak_job = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)["PeakJobMemoryUsed"]
        win32job.TerminateJobObject(job, 0)
        deadline = time.monotonic() + 5
        while win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
            if time.monotonic() >= deadline:
                raise RuntimeError("Trial child did not exit")
            time.sleep(.05)
        # A debugger can return zero after its debuggee hit an unhandled exception.
        if Path(args.command[0]).name.lower() == 'cdb.exe':
            stdout.flush()
            if debuggee_fault(args.out.with_suffix(".stdout")):
                reason = "debuggee_fault"
        result = dict(affinity=mask, limit_mb=args.mb, cpu_percent=20, seconds=round(time.monotonic()-started,2),
            exit=exit_code, reason=reason, peak_job_mb=round(peak_job/(1024*1024),2),
            peak_sampled_private_mb=round(peak_total/(1024*1024),2), remaining_processes=0,
            root_pid=pid, started_at=started_at, exit_hex=f"0x{code:08X}",
            pids=sorted(seen), minimum_available_mb=minimum, available_mb_before=available, available_mb_after=free_mb()[0],
            admission_samples=stable, commit_available_mb_before=commit, minimum_commit_available_mb=min_commit,
            processes=[dict(pid=p, image=images.get(p), peak_private_bytes=peaks.get(p)) for p in sorted(seen)])
        with args.out.open("x", encoding="utf8") as report:
            json.dump(result, report, indent=2)
        print(json.dumps({k: v for k, v in result.items() if k not in ("processes", "pids")}))
        if code or reason != "completed":
            raise SystemExit(1)
finally:
    if process:
        if win32event.WaitForSingleObject(process, 0) != win32event.WAIT_OBJECT_0:
            if assigned:
                win32job.TerminateJobObject(job, 9)
            else:
                win32process.TerminateProcess(process, 9)
            win32event.WaitForSingleObject(process, 5000)
        process.Close()
    if thread:
        thread.Close()
    job.Close()

