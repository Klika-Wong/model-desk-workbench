import os, runpy
from pathlib import Path
import socket
import subprocess
import sys
home = Path(__file__).resolve().parent
os.environ["WORKBENCH_HOME"] = str(home)

def start_local(port, command):
    with socket.socket() as probe:
        probe.settimeout(.2)
        if probe.connect_ex(("127.0.0.1", port)):
            subprocess.Popen(command, cwd=home, creationflags=subprocess.CREATE_NO_WINDOW,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_services():
    from first_use import network
    if not network()["gateway"]:
        return
    start_local(18779, [str(home / ".runtime/venv/Scripts/pythonw.exe"),
                        str(home / "应用/协作核心/workbuddy_gateway.py"), "serve"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--start-services"]:
        sys.path.insert(0, str(home / "应用/协作核心"))
        start_services()
        sys.exit(0)
    if sys.argv[1:] == ["--gateway"]:
        core = home / "应用" / "协作核心"
        sys.path.insert(0, str(core))
        import workbuddy_gateway
        with socket.socket() as probe:
            probe.settimeout(.4)
            if probe.connect_ex(("127.0.0.1", workbuddy_gateway.PORT)) == 0:
                sys.exit("本机网关端口已被占用。请检查已开的网关或占用端口的程序。")
        print("独立模型网关：" + workbuddy_gateway.BASE + "。按 Ctrl+C 停止。", flush=True)
        workbuddy_gateway.serve(standalone=True)
        sys.exit(0)
    sys.path.insert(0, str(home / "应用/协作核心"))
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
