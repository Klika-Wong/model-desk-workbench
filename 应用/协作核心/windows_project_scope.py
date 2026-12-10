"""Launch an ACP child under a per-worktree Windows AppContainer. The parent owns the job."""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import os
from pathlib import Path
import subprocess
import sys


def identity(project, workdir):
    paths = [os.path.normcase(str(Path(path).resolve())) for path in (project, workdir)]
    return hashlib.sha256("\0".join(paths).encode("utf-8")).hexdigest()[:32]


def policy_file(project, workdir):
    return Path(os.environ["LOCALAPPDATA"]) / "personal-workbench" / "project-isolation" / identity(project, workdir) / "required"


def owner_policy(project):
    return policy_file(project, project).parent / "protected-project"


def required(project, workdir):
    return os.name == "nt" and (owner_policy(project).is_file() or policy_file(project, workdir).is_file())


class Startup(C.Structure):
    _fields_ = [
        ("cb", W.DWORD), ("reserved", C.c_void_p), ("desktop", C.c_void_p), ("title", C.c_void_p),
        ("x", W.DWORD), ("y", W.DWORD), ("width", W.DWORD), ("height", W.DWORD),
        ("cols", W.DWORD), ("rows", W.DWORD), ("fill", W.DWORD), ("flags", W.DWORD),
        ("show", W.WORD), ("reserved_size", W.WORD), ("reserved_data", C.c_void_p),
        ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE), ("attributes", C.c_void_p),
    ]


class Process(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


class Capabilities(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("caps", C.c_void_p), ("count", W.DWORD), ("reserved", W.DWORD)]


class SidAttributes(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("flags", W.DWORD)]


def function(library, name, result, *args):
    api = getattr(library, name)
    api.argtypes, api.restype = args, result
    return api


def check(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


def profile(name):
    userenv = C.WinDLL("userenv", use_last_error=True)
    sid = C.c_void_p()
    result = function(userenv, "CreateAppContainerProfile", C.c_long, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR,
                      C.c_void_p, W.DWORD, C.POINTER(C.c_void_p))(name, name, "Workbench project", None, 0, C.byref(sid))
    if result & 0xffffffff == 0x800700b7:  # ERROR_ALREADY_EXISTS
        result = function(userenv, "DeriveAppContainerSidFromAppContainerName", C.c_long, W.LPCWSTR,
                          C.POINTER(C.c_void_p))(name, C.byref(sid))
    if result < 0:
        raise OSError("AppContainer profile HRESULT 0x%08x" % (result & 0xffffffff))
    return sid


def child_environment(home, binary, local_proxy=None):
    names = ("SystemRoot", "SystemDrive", "ComSpec", "windir", "ProgramData", "ProgramFiles",
             "ProgramFiles(x86)", "USERNAME", "USERDOMAIN", "PUBLIC", "ALLUSERSPROFILE", "OS",
             "PROCESSOR_ARCHITECTURE", "HOMEDRIVE", "HOMEPATH")
    env = {name: os.environ[name] for name in names if name in os.environ}
    # The trusted parent resolves the user's network mode before isolation.
    # Only pass credential-free HTTP proxy endpoints and the matching bypass list.
    from urllib.parse import urlsplit
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        value = os.environ.get(key)
        if value:
            address = urlsplit(value)
            if address.scheme in ("http", "https") and address.hostname and address.username is None and address.password is None and not address.query and not address.fragment and address.path in ("", "/"):
                env[key] = value
    if os.environ.get("NO_PROXY"):
        env["NO_PROXY"] = os.environ["NO_PROXY"]
    if local_proxy:
        env.update(HTTP_PROXY=local_proxy, HTTPS_PROXY=local_proxy, ALL_PROXY=local_proxy,
                   NO_PROXY="localhost,127.0.0.1,::1")
    env.update(USERPROFILE=str(home), HOME=str(home), APPDATA=str(home / "roaming"),
               LOCALAPPDATA=str(home / "local"), TEMP=str(home / "temp"), TMP=str(home / "temp"),
               PATH=str(binary.parent) + ";" + str(Path(os.environ["SystemRoot"]) / "System32"))
    return "\0".join(key+"="+value for key, value in sorted(env.items(), key=lambda item:item[0].lower())) + "\0\0"


def run_child(sid, cwd, args, home, stdio, on_verified=None, local_proxy=None):
    import win32job
    k = C.WinDLL("kernel32", use_last_error=True)
    adv = C.WinDLL("advapi32", use_last_error=True)
    ptr, size, ref = C.c_void_p, C.c_size_t, C.byref
    close = function(k, "CloseHandle", W.BOOL, W.HANDLE)
    free = function(k, "LocalFree", ptr, ptr)
    count = size()
    init = function(k, "InitializeProcThreadAttributeList", W.BOOL, ptr, W.DWORD, W.DWORD, C.POINTER(size))
    init(None, 2, 0, ref(count))
    buffer = C.create_string_buffer(count.value)
    check(init(buffer, 2, 0, ref(count)))
    capability = ptr()
    job = None
    pi = Process()
    try:
        # internetClient only. No privateNetwork capability or loopback exemption.
        check(function(adv, "ConvertStringSidToSidW", W.BOOL, W.LPCWSTR, C.POINTER(ptr))("S-1-15-3-1", ref(capability)))
        cap = SidAttributes(capability, 4)
        security = Capabilities(sid, C.cast(ref(cap), ptr), 1, 0)
        handles = (W.HANDLE * 3)(*stdio)
        update = function(k, "UpdateProcThreadAttribute", W.BOOL, ptr, W.DWORD, size, ptr, size, ptr, ptr)
        for attribute, value in ((0x20009, security), (0x20002, handles)):
            check(update(buffer, 0, attribute, ref(value), C.sizeof(value), None, None))
        startup = Startup()
        startup.cb = C.sizeof(startup)
        startup.attributes = C.cast(buffer, ptr)
        startup.flags = 0x100  # STARTF_USESTDHANDLES
        startup.stdin, startup.stdout, startup.stderr = stdio
        job = win32job.CreateJobObject(None, "")
        settings = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        settings["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, settings)
        env = C.create_unicode_buffer(child_environment(home, Path(args[0]), local_proxy))
        command = C.create_unicode_buffer(subprocess.list2cmdline(args))
        create = function(k, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, ptr, ptr, W.BOOL,
                          W.DWORD, ptr, W.LPCWSTR, C.POINTER(Startup), C.POINTER(Process))
        flags = 0x08000000 | 0x80000 | 0x400 | 4  # hidden, extended attributes, Unicode, suspended
        check(create(args[0], command, None, None, True, flags, env, str(cwd), ref(startup), ref(pi)))
        win32job.AssignProcessToJobObject(job, pi.process)
        token = ptr()
        check(function(adv, "OpenProcessToken", W.BOOL, ptr, W.DWORD, C.POINTER(ptr))(pi.process, 8, ref(token)))
        try:
            needed = W.DWORD()
            query = function(adv, "GetTokenInformation", W.BOOL, ptr, W.DWORD, ptr, W.DWORD, C.POINTER(W.DWORD))
            query(token, 31, None, 0, ref(needed))  # TokenAppContainerSid
            data = C.create_string_buffer(needed.value)
            check(query(token, 31, data, needed.value, ref(needed)))
            actual = C.cast(data, C.POINTER(ptr))[0]
            if not actual or not function(adv, "EqualSid", W.BOOL, ptr, ptr)(actual, sid):
                raise PermissionError("Unexpected AppContainer identity")
        finally:
            close(token)
        if on_verified:
            on_verified(pi.pid)
        if function(k, "ResumeThread", W.DWORD, W.HANDLE)(pi.thread) == 0xffffffff:
            raise C.WinError(C.get_last_error())
        if function(k, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)(pi.process, 0xffffffff) != 0:
            raise C.WinError(C.get_last_error())
        code = W.DWORD()
        check(function(k, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))(pi.process, ref(code)))
        return code.value
    finally:
        if pi.process:
            function(k, "TerminateProcess", W.BOOL, W.HANDLE, W.UINT)(pi.process, 1)
            function(k, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)(pi.process, 5000)
            close(pi.thread)
            close(pi.process)
        if job is not None:
            job.Close()
        if capability:
            free(capability)
        function(k, "DeleteProcThreadAttributeList", None, ptr)(buffer)


def read_token(project, workdir, pid):
    """Pin a token for client-side reads; require the enrolled AppContainer SID."""
    import win32api
    import win32security

    if type(pid) is not int or pid <= 0:
        raise ValueError("无效的隔离进程标识。")
    process = win32api.OpenProcess(0x1000, False, pid)
    try:
        token = win32security.OpenProcessToken(process, 0x0008 | 0x0002)
    finally:
        process.Close()
    try:
        sid = profile("Workbench.Scope." + identity(project, workdir))
        adv = C.WinDLL("advapi32", use_last_error=True)
        try:
            query = function(adv, "GetTokenInformation", W.BOOL, C.c_void_p, W.DWORD,
                             C.c_void_p, W.DWORD, C.POINTER(W.DWORD))
            size = W.DWORD()
            query(int(token), 31, None, 0, C.byref(size))
            buf = C.create_string_buffer(size.value)
            check(query(int(token), 31, buf, size.value, C.byref(size)))
            actual = C.cast(buf,C.POINTER(C.c_void_p))[0]
            if not actual or not function(adv,"EqualSid",W.BOOL,C.c_void_p,C.c_void_p)(sid,actual):
                raise PermissionError("隔离进程身份不符。")
            return win32security.DuplicateToken(token, win32security.SecurityImpersonation)
        finally:
            function(adv,"FreeSid",C.c_void_p,C.c_void_p)(sid)
    finally:
        token.Close()


def run_acp(project, workdir, *, login=False, relay=False):
    import msvcrt
    policy = policy_file(project, workdir)
    if not policy.is_file():
        raise PermissionError("Missing required project scope")
    # The elevated provisioner, if used, only touches the checkout. The CLI
    # and separate user profile are installed ahead of time by the desktop user.
    private = policy.parent
    binary, home = private / "bin" / "agy.exe", private / "profile"
    if not binary.is_file() or not home.is_dir():
        raise PermissionError("Isolated runtime has not been provisioned")
    sid = profile("Workbench.Scope." + identity(project, workdir))
    try:
        streams = [sys.stdin, sys.stdout, sys.stderr]
        for stream in streams:
            os.set_inheritable(stream.fileno(), True)
        handles = [msvcrt.get_osfhandle(stream.fileno()) for stream in streams]
        gemini_dir = (home / "gemini").relative_to(Path.home()).as_posix()
        args = [str(binary), "--settings", '{"modelProvider":"","useG1Credits":false}', "acp",
                "--sandbox", "--include-default-customizations=false", "--gemini-dir", gemini_dir,
                "--app-data-dir", "workbench-carbon-"+identity(project, workdir)]
        if login:
            args.append("--login")
        import json
        def announce(pid):
            print(json.dumps({"workbench_scoped_pid":pid}), flush=True)
        if relay:
            # Isolated Python omits the script directory. Only load our installed helper.
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from scoped_google_relay import local_google_relay
            with local_google_relay(sid, workdir, home, run_child) as proxy:
                return run_child(sid, workdir, args, home, handles,
                                 on_verified=None if login else announce, local_proxy=proxy)
        return run_child(sid, workdir, args, home, handles, on_verified=None if login else announce)
    finally:
        function(C.WinDLL("advapi32"), "FreeSid", C.c_void_p, C.c_void_p)(sid)


if __name__ == "__main__":
    sys.exit(run_acp(*sys.argv[1:3], login="--login" in sys.argv[3:], relay="--local-relay" in sys.argv[3:]))
