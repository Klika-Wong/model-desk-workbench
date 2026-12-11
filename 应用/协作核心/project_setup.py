"""Attach local MCP clients to the same project through their native project settings."""
import json
import os
from pathlib import Path
import sys
import tomllib
from uuid import uuid4

from memory_flow import _unlinked
from project_connector import Exchange

NAME = "personal-workbench"


def connector(project, agent):
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    return dict(command=str(python), args=[str(Path(__file__).with_name("project_connector.py")),
                "--project", str(project), "serve", "--agent", agent])


def configure(project, relative, section, spec, toml=False):
    path = project / relative
    _unlinked(path)
    original = path.read_bytes() if path.exists() else None
    text = original.decode("utf-8-sig") if original is not None else ""
    config = (tomllib.loads(text) if toml else json.loads(text)) if text.strip() else {}
    servers = config.setdefault(section, {})
    if NAME in servers:
        return "configured" if servers[NAME] == spec else "name_conflict"
    servers[NAME] = spec
    if toml:
        value = text.rstrip() + "\n\n[mcp_servers.personal-workbench]\n" + "".join(
            f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in spec.items())
        tomllib.loads(value)
    else:
        value = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        tmp.write_text(value, encoding="utf-8")
        if original is None:
            os.link(tmp, path)
        elif path.read_bytes() == original:
            os.replace(tmp, path)
        else:
            return "changed_during_setup"
    finally:
        tmp.unlink(missing_ok=True)
    return "configured"


def install_guide(project):
    path = project / "AGENTS.md"
    _unlinked(path)
    marker = "<!-- personal-workbench:project-connector -->"
    block = (marker + "\n## 个人中台协作\n\n"
             "通过 personal-workbench 的 workbench_connection 核对项目。"
             "调用 workbench_project_brief 读取摘要，有任务时用 workbench_context_plan 取上下文。"
             "项目决定写入共享记忆，客户端工作笔记使用私有分区。"
             "派给 Antigravity 时用 workbench_antigravity，在同一任务中沿用 topic、会话和明确选择的型号。"
             "等待桌面授权，在 state 中核对实际回复。\n").encode("utf-8")
    # Preserve all existing bytes, including BOM and line endings.
    with path.open("a+b") as stream:
        if os.fstat(stream.fileno()).st_nlink != 1:
            raise ValueError("linked guide refused")
        stream.seek(0)
        original = stream.read()
        if marker in original.decode("utf-8-sig"):
            return
        stream.write((b"\n\n" if original else b"") + block)


def install_project_map(project):
    path = project / ".workbench/项目导航.md"
    _unlinked(path)
    if path.is_file():
        return
    path.parent.mkdir(exist_ok=True)
    folders = [(directory, role) for directory, role in (
        ("src", "源码"), ("应用", "工作台应用"), ("工具", "维护工具"), ("docs", "文档"),
        ("tests", "测试"), ("web", "网页界面"), ("data", "项目数据"),
    ) if (project / directory).is_dir()]
    lines = [f"# {project.name} · 项目导航", "", "## 从哪里开始", "",
             "- 项目规则和工作台连接方式见 `AGENTS.md`，目标和交接背景见 `PROJECT_CONTEXT.md`。",
             "- 新对话先调用 workbench_connection，核对返回的项目路径，再读取 workbench_project_brief。"]
    if (project / "README.md").is_file():
        lines.append("- 项目自己的使用说明见 `README.md`。")
    lines += [f"- `{directory}/` 存放{role}。" for directory, role in folders]
    lines += ["", "## 工作台数据与记忆", "",
              "| 内容 | 位置与用法 |", "| --- | --- |",
              "| 项目登记与配置 | `.workbench/`。本页可补充项目专有目录。 |",
              "| 项目决定与事实 | `.workbench-memory/`。用 workbench_memory_search 找有效记录，用 workbench_memory_propose 提议并核对状态。 |",
              "| 客户端私有笔记 | 工作台根目录的 `.workbench/agent-memory/`，按项目和客户端分区。通过 workbench_private_note 和 workbench_private_recall 访问。 |",
              "| 跨项目共享 | 项目记忆页选择共享来源和条目，导入为候选后确认。 |",
              "| 任务交接和验收 | `.workbench-connector/`。同一任务用 workbench_task_handoff 保留版本，提交后由控制端验收。 |",
              "", "任务另有上下文时，先用 workbench_context_plan 选来源，再用返回的哈希调用 workbench_context_read。", ""]
    try:
        with path.open("x", encoding="utf-8") as output:
            output.write("\n".join(lines))
    except FileExistsError:
        if not path.is_file():
            raise


def setup(home, store):
    import workspace_hub
    project = store.project
    Exchange(project)
    install_project_map(project)
    if not (project / "PROJECT_CONTEXT.md").exists():
        workspace_hub.document(home, store, write=True)
    hosts = store.hosts()
    results = {}
    try:
        install_guide(project)
        results["agent_guide"] = "configured"
    except (ValueError, OSError):
        results["agent_guide"] = "configuration_requires_review"
    for agent, path, section in (("codex", ".codex/config.toml", "mcp_servers"),
                                 ("opencode", "opencode.json", "mcp"),
                                 ("gemini", ".gemini/settings.json", "mcpServers")):
        if not hosts.get(agent, {}).get("installed"):
            results[agent] = "not_installed"
            continue
        try:
            spec = connector(project, agent)
            if agent == "opencode":
                if (project / "opencode.jsonc").exists():
                    results[agent] = "existing_jsonc_requires_merge"
                    continue
                spec = dict(type="local", command=[spec["command"], *spec["args"]], enabled=True)
            for attempt in range(2):
                try:
                    status = configure(project, path, section, spec, toml=agent == "codex")
                except (PermissionError, FileExistsError):
                    if attempt:
                        raise
                    continue
                if status != "changed_during_setup":
                    break
            results[agent] = status
        except (ValueError, AttributeError, TypeError, OSError):
            results[agent] = "configuration_requires_review"
    return results
