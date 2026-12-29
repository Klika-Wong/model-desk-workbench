"""Open the installed Gemini CLI in a visible Windows terminal for a workbench project."""
import json
import os
from pathlib import Path
import shutil
import subprocess

from memory_flow import _validated_project
from worktree_runner import load_workspace_roots


def launch(project):
    directory = _validated_project(project)
    if os.name != "nt":
        raise ValueError("工作台打开 Gemini CLI 交互窗口仅支持 Windows。请在项目目录的终端中直接运行 gemini。")
    exe = shutil.which("gemini.exe")
    if exe:
        args = [exe]
    else:
        npm_shim = shutil.which("gemini.cmd")
        node = shutil.which("node.exe")
        if not npm_shim or not node:
            raise ValueError("找不到已安装的 Gemini CLI 或 Node.js。")
        package = Path(npm_shim).parent / "node_modules/@google/gemini-cli"
        manifest = json.loads((package / "package.json").read_bytes())
        entry = (package / manifest["bin"]["gemini"]).resolve(strict=True)
        if manifest["name"] != "@google/gemini-cli" or not entry.is_relative_to(package.resolve()):
            raise ValueError("Gemini CLI 安装入口无效。")
        args = [node, str(entry)]
    from harness_keys import launch_env
    from first_use import proxy_env
    proc = subprocess.Popen(args, cwd=directory, env=launch_env("gemini", proxy_env()), creationflags=subprocess.CREATE_NEW_CONSOLE,
                            close_fds=True)
    return dict(project=str(directory), pid=proc.pid)


def serve():
    from mcp.server.fastmcp import FastMCP
    server = FastMCP("workbench-gemini-cli", log_level="ERROR")
    home = Path(__file__).resolve().parents[2]

    @server.tool()
    def open_gemini_cli(project: str) -> dict:
        """Open the interactive Gemini CLI terminal for the requested registered project.
        Supply the absolute current workspace directory, only when the user asks to open Gemini CLI."""
        target = Path(project)
        if not target.is_absolute() or target not in {Path(r["path"]) for r in load_workspace_roots(home)}:
            raise ValueError("请先在个人中台挂载此项目，再传入相同的项目绝对路径。")
        return launch(target)

    server.run(transport="stdio")


if __name__ == "__main__":
    serve()
