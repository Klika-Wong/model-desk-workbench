"""Check the installed V6 source in bounded jobs. Never replace the active dist."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    guard = Path(__file__).resolve().with_name("受限复测.py")
    ui = guard.parents[2] / "应用" / "前端v6"
    node = shutil.which("node.exe")
    if not node or not (ui / "node_modules/typescript/bin/tsc").is_file():
        raise SystemExit("需要 Node 和已安装的项目依赖")
    report = Path(tempfile.mkdtemp(prefix="wb-check-")).resolve()
    print(report, flush=True)
    env = dict(os.environ, NODE_OPTIONS="--v8-pool-size=2", GOMAXPROCS="2",
               UV_THREADPOOL_SIZE="2", RAYON_NUM_THREADS="2")
    # Vite needs WebAssembly. --jitless is used only for the TypeScript compiler.
    steps = [
        ("types", "--jitless", "node_modules/typescript/bin/tsc", "--noEmit", "-p", "tsconfig.json"),
        ("build", "--no-opt", "node_modules/vite/bin/vite.js", "build", "--configLoader", "runner",
         "--outDir", str(report / "dist")),
        ("contract", "--no-opt", "tests/run-contract.mjs"),
    ]
    for name, flag, *args in steps:
        command = [sys.executable, str(guard), "--single-core", "--mb", "740", "--wait", "30",
                   "--seconds", "145", "--cwd", str(ui), "--out", str(report / (name + ".json")),
                   node, flag, "--single-threaded", *args]
        code = subprocess.run(command, env=env, creationflags=subprocess.CREATE_NO_WINDOW).returncode
        if code:
            raise SystemExit(f"{name} 未通过，已停止，未重试。记录在 {report}")


if __name__ == "__main__":
    main()
