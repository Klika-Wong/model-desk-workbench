"""Register local Codex projects and project-bound working folders for cloud projects."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

HOME = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HOME / "应用/协作核心"))
from memory_flow import _unlinked, _validated_project
from project_setup import setup
from v6_store import V6Store
from worktree_runner import add_workspace_root, load_workspace_roots


def project_folder(row):
    kind, name = row["projectKind"], row["label"]
    if kind == "local" and row.get("hostId") in (None, "local"):
        raw = row.get("path")
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            raise ValueError("本机项目缺少绝对路径")
        return _validated_project(raw), name
    if kind != "chatgpt":
        raise ValueError("项目需要在所属主机接入")
    project_id = row["projectId"]
    if not re.fullmatch(r"g-p-[a-zA-Z0-9_-]+", project_id):
        raise ValueError("无法识别云项目标识")
    project = HOME / "项目资料" / "ChatGPT" / project_id
    _unlinked(project)
    project.mkdir(parents=True, exist_ok=True)
    brief = project / "PROJECT_CONTEXT.md"
    _unlinked(brief)
    try:
        with brief.open("x", encoding="utf-8") as f:
            f.write(f"# {name}\n\n此目录存放 ChatGPT 云项目「{name}」在本机的资料、任务和记忆。"
                    f"云项目标识为 `{project_id}`。云端对话和文件需要按需另行导入。\n\n"
                    "### match: 项目导航 记忆架构 文件夹架构\n- .workbench/项目导航.md\n")
    except FileExistsError:
        if not brief.is_file():
            raise
    return project, f"{name}（云项目本地资料）"


def register_navigation_route(project):
    # User-authored project briefs retain their original bytes and line endings.
    brief = project / "PROJECT_CONTEXT.md"
    _unlinked(brief)
    with brief.open("r+b") as stream:
        if os.fstat(stream.fileno()).st_nlink != 1:
            raise ValueError("不支持硬链接项目摘要")
        original = stream.read()
        route = "### match: 项目导航 记忆架构 文件夹架构"
        if route in original.decode("utf-8-sig").splitlines():
            return
        newline = "\r\n" if b"\r\n" in original else "\n"
        block = newline.join(("", "", route, "- .workbench/项目导航.md", "")).encode("utf-8")
        from project_brief import MAX_BYTES
        if len(original) + len(block) > MAX_BYTES:
            raise ValueError("项目摘要超过上下文路由的大小限制")
        stream.write(block)


def sync(catalog):
    if catalog.get("schemaVersion") != 2 or not isinstance(catalog.get("projects"), list):
        raise ValueError("需要 Codex list_projects 的第二版项目清单")
    registered = {Path(r["path"]) for r in load_workspace_roots(HOME)}
    results = []
    for row in catalog["projects"]:
        try:
            project, label = project_folder(row)
            store = V6Store(project, hosts_override={"codex": True})
            clients = setup(HOME, store)
            register_navigation_route(project)
            if project not in registered:
                add_workspace_root(HOME, project, label)
                registered.add(project)
            results.append(dict(name=label, path=str(project), codex=clients["codex"], guide=clients["agent_guide"]))
        except (ValueError, OSError, KeyError) as exc:
            results.append(dict(name=row.get("label", ""), error=type(exc).__name__))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path, help="Codex list_projects 返回的 JSON 清单")
    args = parser.parse_args()
    results = sync(json.loads(args.catalog.read_text(encoding="utf-8-sig")))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    sys.exit(any(row.get("codex") != "configured" or row.get("guide") != "configured" for row in results))
