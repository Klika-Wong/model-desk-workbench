import os, runpy
from pathlib import Path
import subprocess
import sys
home = Path(__file__).resolve().parent
os.environ["WORKBENCH_HOME"] = str(home)

_fault_log = None

def enable_desktop_fault_log():
    """Keep a process-specific traceback file open for native desktop failures."""
    global _fault_log
    if _fault_log is not None:
        return Path(_fault_log.name)
    import faulthandler
    from first_use import settings_dir
    path = settings_dir() / "logs" / f"desktop-fault-{os.getpid()}.log"
    stream = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a", encoding="utf-8")
        import atexit
        from datetime import datetime
        def checkpoint(event):
            try:
                stamp = datetime.now().astimezone().isoformat(timespec="seconds")
                stream.write(f"{stamp} {event} pid={os.getpid()} python={sys.version.split()[0]}\n")
                stream.flush()
            except (OSError, ValueError):
                pass
        checkpoint("startup")
        faulthandler.enable(file=stream, all_threads=True)
        atexit.register(checkpoint, "atexit")
    except OSError:
        if stream is not None:
            stream.close()
        return None
    _fault_log = stream
    return path


def start_services(*, detached=False):
    from first_use import network
    if network()["gateway"]:
        from workbuddy_gateway import start_desktop_gateway, wait_for_gateway_binding
        if detached:
            process = subprocess.Popen([sys.executable, str(home / "应用/协作核心/workbuddy_gateway.py"), "serve"],
                             cwd=home, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            notice = wait_for_gateway_binding(process)
            if notice:
                raise SystemExit(notice)
        else:
            start_desktop_gateway()


if __name__ == "__main__":
    if sys.argv[1:] == ["--start-services"]:
        sys.path.insert(0, str(home / "应用/协作核心"))
        start_services(detached=True)
        sys.exit(0)
    if sys.argv[1:] == ["--gateway"]:
        if os.name != "nt":
            raise SystemExit("WorkBuddy 模型网关仅支持 Windows。")
        core = home / "应用" / "协作核心"
        sys.path.insert(0, str(core))
        import workbuddy_gateway
        print("独立模型网关：" + workbuddy_gateway.BASE + "。按 Ctrl+C 停止。", flush=True)
        workbuddy_gateway.serve(standalone=True)
        sys.exit(0)
    sys.path.insert(0, str(home / "应用/协作核心"))
    enable_desktop_fault_log()
    from first_use import proxy_env
    configured_env = proxy_env()
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        os.environ.pop(key,None)
    for key, value in configured_env.items():
        if key.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
            os.environ[key] = value
    main = runpy.run_path(str(home / "应用" / "桌面程序" / "main.py"))["main"]
    def desktop_services():
        import threading
        from machine_status import start_harness
        def launch_optional():
            try:
                start_harness()
            except (OSError, subprocess.SubprocessError):
                pass
        threading.Thread(target=launch_optional, daemon=True).start()
        start_services()
    raise SystemExit(main(desktop_services))
