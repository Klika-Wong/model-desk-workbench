"""One-shot Windows terminal broker. Never executes a command outside AppContainer."""
import tempfile
import ctypes as ct
from ctypes import wintypes as w
import os
from pathlib import Path
import sys
import uuid

P = ct.c_void_p
SIZE = ct.c_size_t
kernel = ct.WinDLL("kernel32", use_last_error=True)
adv = ct.WinDLL("advapi32", use_last_error=True)
userenv = ct.WinDLL("userenv", use_last_error=True)


class Startup(ct.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", P), ("desktop", P), ("title", P),
                ("dimensions", w.DWORD * 7), ("flags", w.DWORD), ("show", w.WORD),
                ("n", w.WORD), ("blob", P), ("stdin", w.HANDLE), ("stdout", w.HANDLE),
                ("stderr", w.HANDLE), ("attrs", P)]


class Process(ct.Structure):
    _fields_ = [("handle", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class Capabilities(ct.Structure):
    _fields_ = [("sid", P), ("capabilities", P), ("count", w.DWORD), ("reserved", w.DWORD)]


def api(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes, fn.restype = args, result
    return fn


def require(ok):
    if not ok:
        raise ct.WinError(ct.get_last_error())


def launch(folder, sid, command, *, argv=None):
    # Only this one-shot broker and its child. Do not let a loader dialog stall the job.
    mode = api(kernel, "GetErrorMode", w.UINT)()
    api(kernel, "SetErrorMode", w.UINT, w.UINT)(mode | 0x0001 | 0x8000)
    import msvcrt
    import win32api
    import win32security as sec
    root = Path(win32api.GetWindowsDirectory())
    system = root / "System32"
    exe = system / "cmd.exe"
    args = f'"{exe}" /d /s /c "{command}"'
    if argv is not None:
        import subprocess
        exe = Path(argv[0])
        args = subprocess.list2cmdline(argv)
    if len(args.encode("utf-16-le")) > 8190 * 2:
        raise ValueError("命令太长")
    env = {"SystemRoot":root, "WINDIR":root, "PATH":system, "TEMP":folder, "TMP":folder,
           "USERPROFILE":folder,"LOCALAPPDATA":folder, "APPDATA":folder, "ComSpec":system/"cmd.exe"}
    block = ct.create_unicode_buffer("".join(f"{k}={v}\0" for k,v in sorted(env.items())))
    init = api(kernel, "InitializeProcThreadAttributeList", w.BOOL, P, w.DWORD, w.DWORD, P)
    add = api(kernel, "UpdateProcThreadAttribute", w.BOOL, P, w.DWORD, SIZE, P, SIZE, P, P)
    size = SIZE()
    init(None, 2, 0, ct.byref(size))
    buf = ct.create_string_buffer(size.value)
    require(init(buf, 2, 0, ct.byref(size)))
    caps = Capabilities(sid, None, 0, 0)
    pi = Process()
    close = api(kernel, "CloseHandle", w.BOOL, w.HANDLE)
    try:
        # The broker is a dedicated process. The child can inherit only NUL and the two output pipes.
        with open(os.devnull, "rb") as null:
            handles = (w.HANDLE*3)(*(msvcrt.get_osfhandle(s.fileno()) for s in (null, sys.stdout, sys.stderr)))
            for h in handles:
                os.set_handle_inheritable(h, True)
            require(add(buf, 0, 0x20002, handles, ct.sizeof(handles), None, None))
            require(add(buf, 0, 0x20009, ct.byref(caps), ct.sizeof(caps), None, None))
            si = Startup(cb=ct.sizeof(Startup), flags=0x100, attrs=ct.addressof(buf),
                         stdin=handles[0], stdout=handles[1], stderr=handles[2])
            create = api(kernel, "CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, P, P, w.BOOL,
                         w.DWORD, P, w.LPCWSTR, P, P)
            # NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT | UNICODE_ENVIRONMENT | SUSPENDED
            require(create(str(exe), ct.create_unicode_buffer(args), None, None, True,
                           0x08080404, block, str(folder), ct.byref(si), ct.byref(pi)))
        token = sec.OpenProcessToken(pi.handle, 8)
        try:
            flag, length = w.DWORD(), w.DWORD()
            info = api(adv, "GetTokenInformation", w.BOOL, w.HANDLE, w.DWORD, P, w.DWORD, P)
            # TokenIsAppContainer, checked before any user code runs.
            require(info(int(token), 29, ct.byref(flag), 4, ct.byref(length)))
            if flag.value != 1:
                raise RuntimeError("AppContainer 未生效")
            # TokenAppContainerSid is a TOKEN_APPCONTAINER_INFORMATION pointing into the buffer.
            identity = ct.create_string_buffer(256)
            require(info(int(token), 31, identity, ct.sizeof(identity), ct.byref(length)))
            actual = P.from_buffer(identity).value
            if not actual or not api(adv, "EqualSid", w.BOOL, P, P)(sid, actual):
                raise RuntimeError("AppContainer 身份不符")
            in_job = w.BOOL()
            require(api(kernel, "IsProcessInJob", w.BOOL, w.HANDLE, w.HANDLE, P)(
                pi.handle, None, ct.byref(in_job)))
            if not in_job.value:
                raise RuntimeError("隔离进程未加入任务组")
        finally:
            token.Close()
        if api(kernel, "ResumeThread", w.DWORD, w.HANDLE)(pi.thread) != 1:
            raise RuntimeError("无法启动隔离进程")
        wait = api(kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
        require(wait(pi.handle, 0xffffffff) == 0)
        code = w.DWORD()
        require(api(kernel, "GetExitCodeProcess", w.BOOL, w.HANDLE, P)(pi.handle, ct.byref(code)))
        return code.value
    except BaseException:
        if pi.handle:
            api(kernel, "TerminateProcess", w.BOOL, w.HANDLE, w.UINT)(pi.handle, 1)
        raise
    finally:
        if pi.handle:
            close(pi.thread)
            close(pi.handle)
        api(kernel, "DeleteProcThreadAttributeList", None, P)(buf)


class ContainerProfile:
    """Own only a new random AppContainer identity. Do not reuse an existing profile."""
    def __init__(self):
        self.name = "PersonalWorkbench." + uuid.uuid4().hex
        sid = P()
        create = api(userenv, "CreateAppContainerProfile", w.LONG, w.LPCWSTR, w.LPCWSTR,
                     w.LPCWSTR, P, w.DWORD, P)
        result = create(self.name, self.name, self.name, None, 0, ct.byref(sid))
        if result:
            raise OSError(f"无法创建 Windows 隔离配置 (0x{result & 0xffffffff:08X})")
        api(adv, "FreeSid", P, P)(sid)

    def close(self):
        import time
        remove = api(userenv, "DeleteAppContainerProfile", w.LONG, w.LPCWSTR)
        if self.name:
            for delay in (0, .1, .35):
                if delay:
                    time.sleep(delay)
                result = remove(self.name)
                if not result:
                    self.name = None
                    return
            raise OSError(f"无法清理本次 Windows 隔离配置 (0x{result & 0xffffffff:08X})")


def run(command, content, name, *, model=None):
    # Only grant access to a newly created snapshot, never to the project or the broker cwd.
    folder = Path(tempfile.mkdtemp(dir=Path.cwd(), prefix="snapshot-"))
    import win32security as sec
    import win32api
    sid = P()
    derive = api(userenv, "DeriveAppContainerSidFromAppContainerName", w.LONG, w.LPCWSTR, P)
    if derive(name, ct.byref(sid)):
        raise RuntimeError("无法分配隔离标识")
    try:
        length = api(adv, "GetLengthSid", w.DWORD, P)(sid)
        container = sec.SID(ct.string_at(sid, length))
        t = sec.OpenProcessToken(win32api.GetCurrentProcess(), 8)
        try:
            owner = sec.GetTokenInformation(t, sec.TokenUser)[0]
        finally:
            t.Close()
        acl = sec.ACL()
        acl.AddAccessAllowedAceEx(2, 3, 0x1f01ff, owner)
        acl.AddAccessAllowedAceEx(2, 3, 0x1200a9, container)
        sec.SetNamedSecurityInfo(str(folder), sec.SE_FILE_OBJECT, ct.c_long(0x80000004).value, None, None, acl, None)
        if content is not None:
            with (folder / "input.txt").open("xb") as out:
                out.write(content)
        if model is not None:
            # -I deliberately omits the script directory. Only load our adjacent module.
            import importlib.util
            spec = importlib.util.spec_from_file_location("offline_model", Path(__file__).with_name("offline_model.py"))
            adapter = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(adapter)
            argv = adapter.prepare(folder, model)
            return launch(folder, sid, "", argv=argv)
        return launch(folder, sid, command)
    finally:
        api(adv, "FreeSid", P, P)(sid)


if __name__ == "__main__":
    try:
        import json
        import base64
        req = json.load(sys.stdin.buffer)
        content = base64.b64decode(req["content"], validate=True) if req["content"] is not None else None
        code = run(req["command"], content, req["profile"], model=req.get("model"))
    except Exception as exc:
        print("隔离进程启动失败 (%s %s)，未切换到普通权限。" %
              (type(exc).__name__, getattr(exc, "winerror", "")), file=sys.stderr)
        code = 1
    sys.exit(ct.c_long(code).value)
