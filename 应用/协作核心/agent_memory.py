"""Project- and client-bound memory operations shared by desktop companions."""
import hashlib
import os
from pathlib import Path
import re

from memory_flow import MemoryFlow, _unlinked, _validated_project


def memory_home():
    return Path(os.environ.get("WORKBENCH_MEMORY_HOME") or Path(__file__).resolve().parents[2])


def pool_directories(project):
    shared = memory_home() / ".workbench" / "pools" / "public"
    legacy = Path.home() / ".workbench-shared-pool"
    if not os.environ.get("WORKBENCH_MEMORY_HOME") and not shared.exists() and legacy.is_dir():
        shared = legacy
    return {"public": shared, "parent": project.parent / ".workbench-family" / project.name,
            "local": project / ".workbench-shared-pool"}


def validate_agent_id(client, agent_id):
    if agent_id is not None and (not client or not isinstance(agent_id, str)
                                 or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", agent_id)):
        raise ValueError("Agent ID 需绑定客户端并使用小写字母开头的 1 至 48 个字母、数字、下划线或短横线")


def client_store(project, client, agent_id=None):
    validate_agent_id(client, agent_id)
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", client or ""):
        raise ValueError("客户端名称须为小写字母、数字、下划线或短横线")
    canonical = os.path.normcase(str(_validated_project(project)))
    project_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    directory = memory_home() / ".workbench" / "agent-memory" / project_key / client
    if agent_id:
        # Separate from the legacy client's own repository, including on Windows.
        directory = directory.parent / ".agents" / client / ("id-" + agent_id)
    _unlinked(directory)
    directory.mkdir(parents=True, exist_ok=True)
    return MemoryFlow(directory)


def bind_memory_tools(server, project, client, agent_id=None):
    from pool_import import scan_pool_tree

    @server.tool()
    def workbench_shared_catalog(scope: str = "public") -> dict:
        """List published snapshots available for this project. Import selected entries in the desktop."""
        pools = pool_directories(project)
        if scope not in pools:
            raise ValueError("请选择 public、parent 或 local")
        directory = pools[scope]
        _unlinked(directory)
        return {"scope": scope, "tree": scan_pool_tree(directory) if directory.exists() else {"children": []}}

    if not client:
        return
    private = client_store(project, client, agent_id)

    @server.tool()
    def workbench_private_note(title: str, body: str, kind: str = "fact") -> dict:
        """Append a private memory to this project's bound client partition."""
        return private.append_event(client, "propose", kind, {"title": title, "body": body, "scope": "private"})

    @server.tool()
    def workbench_private_recall(query: str = "", limit: int = 20) -> dict:
        """Search this project's bound client notes, including candidates with their status."""
        return private.query(q=query, stage=None, limit=limit)
