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


def connector(project, agent, agent_id=None):
    from agent_memory import validate_agent_id
    validate_agent_id(agent, agent_id)
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    return dict(command=str(python), args=[str(Path(__file__).with_name("project_connector.py")),
                "--project", str(project), "serve", "--agent", agent] + (["--agent-id", agent_id] if agent_id else []))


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
    desktop = ("派给 Antigravity 时用 workbench_antigravity，在同一任务中沿用 topic、会话和明确选择的型号。"
               "等待桌面授权，在 state 中核对实际回复。" if os.name == "nt" else "")
    block = (marker + "\n## 个人中台协作\n\n"
             "通过 personal-workbench 的 workbench_connection 核对项目。"
             "调用 workbench_project_brief 读取摘要，有任务时用 workbench_context_plan 取上下文。"
             "项目决定写入共享记忆，客户端工作笔记使用私有分区。"
             + desktop + "\n\n"
             "按需读资料前，先核对当前项目和本会话可调用的工具。能稳定选源、核对版本时可自主取段；容易漏条件时用指定引用逐段摘录。仅能接收文本的客户端用授权摘录。操作示例见 `.workbench/项目导航.md` 的「按能力取证」。\n").encode("utf-8")
    # Preserve all existing bytes, including BOM and line endings.
    with path.open("a+b") as stream:
        if os.fstat(stream.fileno()).st_nlink != 1:
            raise ValueError("linked guide refused")
        stream.seek(0)
        original = stream.read()
        if marker in original.decode("utf-8-sig"):
            return
        stream.write((b"\n\n" if original else b"") + block)


PROJECT_READING_GUIDE = """## 按能力取证

先确认两件事：当前客户端能从哪里取原文，这个模型能可靠地完成哪一步。以本会话已暴露的工具和实际返回为准。读到资料的权限与修改、同步、发布的授权分别核对。

| 当前条件 | 怎样取用资料 | 可以交付什么 |
| --- | --- | --- |
| 项目绑定正确，模型能选来源、复核版本和例外 | 收到引用就取指定段；有已派任务先选路由来源，再按关键词取段。需要核对限定条件时才前后翻段。 | 引用文件名或记忆标题、行号和返回的版本标识，说明结论适用的范围。 |
| 工具可用，模型容易丢参数、漏条件或混淆来源 | 给它一个明确问题和工作台复制的引用，保留参数原值。先摘录原句，再写该句支持的事实。多来源冲突交由能复核的模型或人判断。 | 单点事实，或写清「还缺哪一段」。同一模型也可在复杂任务中用这一方式。 |
| 模型能推理，但客户端没有窗口工具 | 有本地读取权限且路径明确时，只读获准文件的相关行，注明取得的来源；仅有引用编号时，请有权限的一方提供摘录和出处。 | 依据实际看到的文本回答。只有编号或文件名时，报告尚未取得原文。 |

例如问「验收报告保留多久」。先查「保留」，命中「默认 30 天」时，读相邻的适用条件和例外。轻量模型可摘录这条默认值；要回答某个具体项目，再核对该项目是否符合例外条件。短窗口没有命中，只能说明本次查询没有找到依据。

引用过期时从原条目重新取得引用；项目不符时切回所属项目；访问被拒时按现有授权处理。标记为人类专属的内容保持原有读取边界。引用项目决定前核对记忆阶段，待审或已废弃的条目标注其状态。"""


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
              "", "从工作区的「文件与记忆」查文件或记忆，点「按段查阅」可查关键词、复制 AI 引用。客户端收到引用后用 workbench_reference_read 取当前段。任务有路由来源时先用 workbench_context_plan，再用 workbench_context_window 按词取段；需要更多时才续读。", "",
              PROJECT_READING_GUIDE, ""]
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
