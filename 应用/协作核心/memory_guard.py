"""System pressure guard. Only supervise a workbench-owned Windows Job."""
import ctypes
import os
import time
import subprocess


def headroom():
    # MEMORYSTATUSEX: first two DWORDs, then seven DWORDLONGs.
    if os.name != 'nt':
        return None
    data = (ctypes.c_uint64 * 8)()
    data[0] = ctypes.sizeof(data)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
        raise OSError("无法读取系统内存余量")
    return data[2] // 1048576, data[4] // 1048576


def admit(extra=0):
    free = headroom()
    if free and (free[0] < 2048 + extra or free[1] < 1024):
        raise ValueError(f"系统可用内存或提交余量不足，暂缓启动。可用 {free[0]} MiB，需要 {2048+extra} MiB，提交余量至少 1024 MiB。")


def supervise(proc, seconds):
    end = time.monotonic() + seconds
    low = 0
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("task", seconds)
        try:
            proc.wait(timeout=min(remaining, .4))
            return
        except subprocess.TimeoutExpired:
            if time.monotonic() >= end:
                raise
        try:
            free = headroom()
        except OSError:
            continue
        low = low + 1 if free and (free[0] < 1536 or free[1] < 512) else 0
        if low >= 3 and proc.poll() is None:
            proc.task_stats["low_memory"] = True
            proc.kill()
            proc.wait(timeout=5)
            return
