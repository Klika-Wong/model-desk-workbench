import os, runpy
from pathlib import Path
import socket
import subprocess
home = Path(__file__).resolve().parent
os.environ["WORKBENCH_HOME"] = str(home)

def start_local(port, command):
    with socket.socket() as probe:
        probe.settimeout(.2)
        if probe.connect_ex(("127.0.0.1", port)):
            subprocess.Popen(command, cwd=home, creationflags=subprocess.CREATE_NO_WINDOW,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start_services():
    settings = Path(os.environ["LOCALAPPDATA"]) / "PersonalWorkbench"
    magpie = settings / "magpie.exe"
    if magpie.is_file() and (settings / "magpie-key.dpapi").is_file():
        start_local(3425, [str(home / ".runtime/venv/Scripts/pythonw.exe"),
                           str(home / "应用/协作核心/magpie_offline.py")])
    start_local(18779, [str(home / ".runtime/venv/Scripts/pythonw.exe"),
                        str(home / "应用/协作核心/workbuddy_gateway.py"), "serve"])


main = runpy.run_path(str(home / "应用" / "桌面程序" / "main.py"))["main"]
raise SystemExit(main(start_services))
