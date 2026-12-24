"""Start the managed Magpie binary only under its persistent Windows outbound block."""
import ctypes
import os
from pathlib import Path
import socket
import struct
import subprocess
import threading

import pythoncom
import pywintypes
import win32api
import win32process
from win32com.client import Dispatch
from win32com.shell import shell, shellcon

EXE = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0)) / "PersonalWorkbench/magpie.exe"
DESTINATIONS = {"0.0.0.0-126.255.255.255", "128.0.0.0-255.255.255.255",
                "::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"}


def _active_rule():
    policy = Dispatch("HNetCfg.FwPolicy2")
    if policy.LocalPolicyModifyState == 0 and all(policy.FirewallEnabled(i) for i in (1, 2, 4)):
        for rule in policy.Rules:
            if (rule.Name == "Magpie local only (magpie.exe)" and Path(rule.ApplicationName) == EXE
                    and rule.Enabled and rule.Action == 0 and rule.Direction == 2 and rule.Protocol == 256
                    and rule.Profiles & 7 == 7 and rule.LocalAddresses == "*" and rule.InterfaceTypes == "All"
                    and set(rule.RemoteAddresses.lower().split(",")) == DESTINATIONS):
                return True
    return False


def require_offline():
    pythoncom.CoInitialize()
    try:
        if _active_rule():
            return
    except pywintypes.com_error:
        pass
    finally:
        pythoncom.CoUninitialize()
    raise ValueError("Magpie 的本机防火墙规则未生效，已停止调用")


def _process_image_path(pid):
    try:
        process = win32api.OpenProcess(0x0410, False, pid)
        try:
            return Path(win32process.GetModuleFileNameEx(process, 0))
        finally:
            process.Close()
    except (pywintypes.error, OSError):
        return None


def require_listener():
    """Verify the IPv4 loopback listener belongs to the protected executable."""
    require_offline()
    size = ctypes.c_ulong(0)
    table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    # TCP_TABLE_OWNER_PID_LISTENER rows are six DWORDs, after the row count.
    buf = None
    status = 122
    for _ in range(4):
        status = table(buf, ctypes.byref(size), False, socket.AF_INET, 3, 0)
        if status == 0:
            break
        if status != 122 or size.value == 0:
            break
        buf = ctypes.create_string_buffer(size.value)
    if status == 0 and buf is not None:
        count, = struct.unpack_from("<I", buf)
        for index in range(count):
            _, address, port, _, _, pid = struct.unpack_from("<6I", buf, 4 + 24 * index)
            if address == 0x0100007f and socket.ntohs(port & 0xffff) == 3425:
                image = _process_image_path(pid)
                if image is not None and image == EXE:
                    return
    raise ValueError("本机网关未运行，或监听程序不在受保护的安装路径")


def environment():
    from first_use import network, proxy_env
    if network()["mode"] != "local":
        raise ValueError("使用 Magpie 兼容服务前，请先设置本地网络代理")
    env = proxy_env()
    env.update(NO_PROXY="127.0.0.1,localhost,::1", MAGPIE_ADDR="127.0.0.1:3425")
    return env


_managed_service = None
_service_lock = threading.Lock()


def stop_compatible_service():
    global _managed_service
    with _service_lock:
        if _managed_service is not None:
            _managed_service.stop_windows_tree()
            _managed_service = None


def start_compatible_service():
    with _service_lock:
        _start_compatible_service()


def _start_compatible_service():
    global _managed_service
    import time
    require_offline()
    try:
        require_listener()
        return
    except ValueError:
        pass
    from task_process import TaskProcess
    process = TaskProcess([str(EXE), "serve"], env=environment(),
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _managed_service = process
    for _ in range(16):
        try:
            require_listener()
            return
        except ValueError:
            if process.poll() is not None:
                break
            time.sleep(.15)
    process.stop_windows_tree()
    _managed_service = None
    raise ValueError("兼容服务未就绪，请检查本机代理和 3425 端口")

if __name__ == "__main__":
    require_offline()
    subprocess.Popen([str(EXE), "serve"], env=environment(),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
