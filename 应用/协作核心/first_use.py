"""Local owner settings and first-use commands for a selected project."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import sys
from uuid import uuid4

from memory_flow import _unlinked, _validated_project

APP = Path(__file__).resolve().parents[2]


def settings_dir():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "PersonalWorkbench"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def validated_network(mode=None, port=None, gateway=None):
    if mode not in ("system", "direct", "local") or type(port) is not int or not 1 <= port <= 65535 or type(gateway) is not bool:
        raise ValueError("请检查代理模式和端口。")
    return dict(mode=mode, port=port, gateway=gateway)


def network_state():
    root = settings_dir()
    defaults = dict(mode="local", port=7897, gateway=False)
    try:
        record = json.loads((root / "network.json").read_text(encoding="utf-8-sig"))
        settings = validated_network(**record)
        # A profile copied from Windows must not start the gateway on another OS.
        if os.name != "nt" and settings["gateway"]:
            return dict(settings, gateway=False), "WorkBuddy 模型网关仅支持 Windows，已在本机停用。"
        return settings, ""
    except FileNotFoundError:
        return defaults, ""
    except (OSError, ValueError, TypeError):
        return defaults, "网络配置无法读取，已临时使用本地代理并关闭桌面网关。请核对后保存设置。"


def network():
    return network_state()[0]


def gateway_disabled():
    return (settings_dir() / "network.json").is_file() and not network()["gateway"]


def save_network(mode, port, gateway):
    settings = validated_network(mode, port, gateway)
    path = settings_dir() / "network.json"
    if network_state()[1]:
        shutil.copyfile(path, path.with_name("network.invalid-" + uuid4().hex + ".bak"))
    write_json(path, settings)


def windows_proxy_bypass():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
                return []
            rules = winreg.QueryValueEx(key, "ProxyOverride")[0]
    except OSError:
        return []
    hosts = []
    for item in str(rules).split(";"):
        host = item.strip()
        if host.startswith("*."):
            host = host[1:]
        if host == "*" or re.fullmatch(r"[\w.:-]+|\[[a-fA-F0-9:]+\](?::\d+)?", host):
            hosts.append(host)
    return hosts


def proxy_env():
    from urllib.request import getproxies
    config = network()
    from harness_keys import isolate_environment
    env = isolate_environment(os.environ)
    values = getproxies() if config["mode"] == "system" else {}
    if os.name == "nt" and values.get("no") and not any(values.get(k) for k in ("http", "https", "all")):
        from urllib.request import getproxies_registry
        values = {**getproxies_registry(), **values}
    if config["mode"] == "local":
        values = dict.fromkeys(("http", "https", "all"), "http://127.0.0.1:" + str(config["port"]))
    for key in list(env):
        if key.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            del env[key]
    for key in ("http", "https", "all"):
        if values.get(key):
            env[key.upper() + "_PROXY"] = values[key]
    bypass = [entry.strip() for entry in values.get("no", "").split(",")]
    if config["mode"] == "system" and os.name == "nt":
        bypass.extend(windows_proxy_bypass())
    bypass.extend(["127.0.0.1", "localhost", "::1"])
    env["NO_PROXY"] = "*" if config["mode"] == "direct" else ",".join(dict.fromkeys(x for x in bypass if x))
    return env


def registry(project):
    key = hashlib.sha256(os.path.normcase(str(project.resolve())).encode()).hexdigest()
    return settings_dir() / "harnesses" / key


def register(project, name, executable, folder):
    name = name.strip()
    if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ValueError("请填写工具名称。")
    if not executable and not folder:
        raise ValueError("请选择程序或记忆目录。")
    if executable and not (Path(executable).is_absolute() and Path(executable).is_file()):
        raise ValueError("程序路径无效。")
    if folder:
        directory = Path(folder)
        _unlinked(directory)
        if not directory.is_absolute() or not directory.is_dir() or directory == directory.parent:
            raise ValueError("请选择具体的记忆目录。")
    key = hashlib.sha256(name.casefold().encode()).hexdigest()[:24]
    write_json(registry(project) / (key + ".json"), dict(name=name, executable=executable, folder=folder))


def custom(project):
    return {p.stem: json.loads(p.read_text(encoding="utf8")) for p in sorted(registry(project).glob("*.json"))}


def user_files(project):
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    opencode = Path(os.environ.get("OPENCODE_CONFIG_DIR") or Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "opencode")
    files = {}
    def add(client, key, path):
        try:
            _unlinked(path)
            if path.is_file() and path.stat().st_nlink == 1:
                files[key] = (client, path)
        except (ValueError, OSError):
            pass
    for client, path in (("Codex", codex/"AGENTS.md"), ("Codex", codex/"memories/MEMORY.md"),
                         ("Claude Code", claude/"CLAUDE.md"), ("Gemini CLI", home/".gemini/GEMINI.md"),
                         ("OpenCode", opencode/"AGENTS.md")):
        add(client, "@user/"+client+"/"+path.name, path)
    for key, item in custom(project).items():
        if not item["folder"]:
            continue
        directory = Path(item["folder"])
        try:
            _unlinked(directory)
            for path in directory.iterdir():
                if path.suffix.lower() in (".md", ".mdc"):
                    add(item["name"], "@custom/"+key+"/"+path.name, path)
        except (ValueError, OSError):
            continue
    return files


def inventory(project):
    from shared_memory import discover, claude_directory, codex_summaries
    from workbuddy_executor import installation_layout
    from stage_executors import resolve_opencode_cli
    from antigravity_acp import executable
    tools = {}
    for name, commands in (("Codex", ("codex",)), ("Claude Code", ("claude",)),
                           ("Gemini CLI", ("gemini",)), ("Cursor", ("cursor", "cursor-agent")),
                           ("Ollama", ("ollama",)), ("GitHub Copilot CLI", ("copilot",)),
                           ("Windsurf", ("windsurf",)), ("Cline", ("cline",))):
        tools[name] = next((p for cmd in commands if (p := shutil.which(cmd))), "")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for name, relative in (("Cursor", "Programs/cursor/Cursor.exe"), ("Windsurf", "Programs/Windsurf/Windsurf.exe")):
            candidate = Path(local) / relative
            if not tools[name] and candidate.is_file():
                tools[name] = str(candidate)
    for name, probe in (("WorkBuddy", lambda: installation_layout().executable),
                        ("OpenCode", resolve_opencode_cli), ("Antigravity", executable)):
        try:
            tools[name] = str(probe())
        except (ValueError, OSError):
            tools[name] = ""
    sources = []
    for row in discover(project):
        key = row["path"]
        if key.startswith("@codex/"):
            path = codex_summaries() / Path(key).name
        elif key.startswith("@claude/"):
            directory = claude_directory(project)
            if directory is None:
                continue
            path = directory / Path(key).name
        else:
            path = project / key
        sources.append(dict(**row, location=str(path), scope="项目"))
    for key, (name, path) in user_files(project).items():
        sources.append(dict(client=name, path=key, location=str(path), scope="用户" if key.startswith("@user/") else "手动登记"))
    return dict(project=str(project), programs=tools, custom=custom(project), sources=sources)


def guidance(project, names):
    windows = os.name == "nt"
    python = Path(sys.executable)
    if windows and python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")

    def quote(path):
        if windows:
            return "'" + str(path).replace("'", "''") + "'"
        return shlex.quote(str(path))

    shell = "PowerShell" if windows else "POSIX Shell"
    tools = "已发现或已登记的工具有 " + "、".join(names) if names else "尚未发现或登记工具"
    cmd = ("& " if windows else "") + quote(python) + " -X utf8 " + quote(Path(__file__).resolve()) + " --project " + quote(project)
    return (f"请帮我接入这个工作台项目。先用 {shell} 命令查看本机路径和来源清单。\n"
            + cmd + " inspect\n" + tools + "。\n核对目标项目后执行以下命令。\n" + cmd + " connect\n"
            "对未识别的工具，用 register --help 查看登记方法。保留已有同名配置并报告冲突。"
            "对于支持本地 stdio MCP 的其他客户端，按该客户端文档接入本项目。程序为 " + quote(python) +
            "，参数依次为 " + quote(Path(__file__).with_name("project_connector.py")) + "、--project、" + quote(project) +
            "、serve、--agent、客户端标识。随后重载 MCP，调用 workbench_project_brief 并回报项目目录。记忆由我在设置中勾选导入。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("inspect", "connect"):
        actions.add_parser(name)
    reg = actions.add_parser("register")
    reg.add_argument("--name", required=True)
    reg.add_argument("--program", default="")
    reg.add_argument("--memory-dir", default="")
    args = parser.parse_args()
    project = _validated_project(args.project)
    if args.action == "register":
        register(project, args.name, args.program, args.memory_dir)
        result = {"registered": args.name}
    elif args.action == "connect":
        from project_setup import setup
        from claude_connection import register_projects
        from v6_store import V6Store
        result = setup(APP, V6Store(project))
        result["claude-code"] = register_projects(APP, [project])[str(project)]
    else:
        result = inventory(project)
    print(json.dumps(result, ensure_ascii=False, indent=2))
