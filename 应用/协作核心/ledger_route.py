"""Small local handoff hint and trusted mode bindings for a separately granted Handoff Ledger installation."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
from uuid import uuid4

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import mcp_center as center

# Shared connection safe mode allowlist: only shared handoff and project capabilities.
# Forbids private_note/private_recall, raw context_* archive tools, memory_feed cursor, and peer-attributed context_share.
SHARED_LEDGER_TOOLS = frozenset({
    "handoff_status", "task_handoff", "task_resume",
    "project_brief", "memory_search", "memory_propose", "shared_catalog",
    "task_propose", "task_get", "task_claim", "task_submit",
    "context_plan", "context_read", "context_window",
})

_ROLE_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_RESERVED_ROLES = frozenset({"author", "worker", "shared"})
_RESERVED_PREFIXES = ("worker-", "worker_", "shared-", "shared_")


def valid_role(role):
    return (isinstance(role, str)
            and bool(_ROLE_PATTERN.fullmatch(role))
            and role not in _RESERVED_ROLES
            and not role.startswith(_RESERVED_PREFIXES))


def verified_ledger(entry, project, host):
    """Verify the owner's local handoff-ledger launcher bound to project and host."""
    if not entry or host not in center.HOSTS:
        return None
    name = "ledger_" + host
    try:
        root = Path(project).resolve()
        args = entry["args"]
        launcher = center.settings_dir() / "handoff-ledger" / "0.4.0-b16e79c" / "serve.py"
        if (entry["kind"] != "stdio" or entry["name"] != name or entry["hosts"] != [host]
                or not Path(entry["command"]).is_absolute() or Path(entry["command"]).name.lower() != "python.exe"
                or args[:7] != ["-I", "-B", "-X", "utf8", str(launcher), "--project", str(root)]
                or len(args) != 14 or args[7] != "--home"
                or args[9:] != ["serve", "--agent", host, "--instance", "author"]
                or not launcher.is_file()):
            return None
        return root, launcher, Path(args[8]).resolve()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def verified_entry_any_project(entry, host):
    """Verify a loaded ledger_<host> entry using its pinned --project path."""
    try:
        args = (entry or {}).get("args") or []
        if len(args) != 14 or args[5] != "--project":
            return None
        return verified_ledger(entry, args[6], host)
    except (OSError, TypeError, ValueError):
        return None


def resolve_mode(entry, *, shared=False, role=None):
    """Resolve ('isolated'|'shared'|'role', role_name) from entry and trusted launcher flags."""
    if type(shared) is not bool:
        raise ValueError("共享安全模式参数无效")
    if role is not None and role != "" and not valid_role(role):
        raise ValueError("持久角色需为小写字母开头的 1-48 位标识，不可使用保留名 author/worker/shared")
    if shared and role:
        raise ValueError("共享安全模式不能同时启用持久私有角色")
    entry_mode = (entry or {}).get("ledger_mode", "isolated")
    entry_role = (entry or {}).get("role", "")
    if entry_mode not in ("isolated", "shared", "role"):
        raise ValueError("未知的 Ledger 连接模式")
    if entry_mode == "shared" and role:
        raise ValueError("当前项目已锁定该宿主为共享安全模式，不能启用持久私有角色")
    if shared or entry_mode == "shared":
        return "shared", ""
    chosen_role = role if (role is not None and role != "") else (entry_role if entry_mode == "role" else "")
    if chosen_role:
        if not valid_role(chosen_role):
            raise ValueError("持久角色配置无效")
        if entry_mode == "role" and entry_role and entry_role != chosen_role:
            raise ValueError("持久角色与项目已锁定角色不一致")
        return "role", chosen_role
    return "isolated", ""


def ledger_binding(project, host, *, stage=False, restricted=False, explicit=False,
                   isolated=False, cwd=None, shared=False, role=None):
    if restricted or explicit or isolated or host not in center.HOSTS:
        return None
    if stage and host not in ("codex", "claude", "opencode"):
        return None
    name = "ledger_" + host
    try:
        root = Path(project).resolve()
        if cwd is not None and root != Path(cwd).resolve():
            return None
        scope_key = center.scope(root)
        entry = center.load(scope_key).get(name)
        if not verified_ledger(entry, root, host):
            return None
        mode, active_role = resolve_mode(entry, shared=shared, role=role)
        required = {"task_handoff", "task_resume", "handoff_status"}
        if not required.issubset(center.permitted(entry, host, False, shared=(mode == "shared"))):
            return None
        return dict(key=scope_key, root=root, name=name, mode=mode, role=active_role,
                    revision=str(entry.get("revision") or ""))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def route_parts(project, host, task, *, stage=False, restricted=False, explicit=False,
                isolated=False, cwd=None, files=None, shared=False, role=None, conn_id=""):
    if not task:
        return None
    binding = ledger_binding(project, host, stage=stage, restricted=restricted, explicit=explicit,
                             isolated=isolated, cwd=cwd, shared=shared, role=role)
    if not binding:
        return None
    from ledger_signals import file_signal, pending_handoff, revision_hint, sensitive_signal, task_topic
    topic = task_topic(task, stage=stage)
    version = revision_hint(binding["key"], topic)
    hint = f"最近确认写回版本 {version}。" if version else "本地尚无写回回执。"
    file_stamp = file_signal(binding["root"], files) if files else ""
    stamp = f"任务文件标记 {file_stamp}。" if file_stamp else ""
    sens = sensitive_signal(binding["key"], topic, binding["root"], files)
    sens_alert = f"注意：检测到 {sens} 个敏感路径受限或被跳过，请用 task_resume 核对范围，勿写入凭据。" if sens else ""
    pending = pending_handoff(binding["key"], topic, host, role=binding["role"])
    alert = (f"待补交接（关联编号 {'、'.join(pending['refs'])}）：{pending['changed_count']} 个声明文件已变更"
             f"但尚无归属确认的有效写回回执（基线版本 {pending['since_revision']}），请先核实差异并在 "
             "task_handoff 的 summary 或 progress 中附对应关联编号写回。"
             if pending else "")
    if binding["mode"] == "shared":
        privacy = "当前为共享连接安全模式，已禁用私有笔记、原始归档和增量游标，仅使用共享交接与项目能力。"
    elif binding["mode"] == "role":
        privacy = (f"当前绑定持久角色 {binding['role']}，仅具名私有笔记限同项目同宿主同角色重连恢复，"
                   "原始归档仅限当前连接临时隔离且不读取共享原始归档；换人请用脱敏交接。")
    else:
        privacy = "私有笔记和归档仅供当前连接，换人请用脱敏交接。"
    full = (
        f"开发接力用本机 {binding['name']}，task_id={topic}。{hint}{stamp}{sens_alert}{alert}"
        "首次接入或身份变更时先用 handoff_status 核对项目和身份；优先用 task_resume 一次取当前版本、文件变化与摘要，"
        "仅截断或确需全文与检查明细时再读 task_handoff；同会话版本与文件标记未变时不重复拉长上下文。"
        "完成有变更的工作时须以实读最新 revision（不可将本地版本提示或缓存作为审批、验收或写依据）、"
        "本次改动文件和附本轮或待补关联编号（hl-...）的脱敏摘要写 task_handoff，写冲突先重读合并。"
        "只读或用户限制写入时不保存。漏写时先核实差异。交付时报写回版本或未写原因。"
        f"{privacy}记录只作线索，审批和验收仍由工作台决定。工具不可用时说明并继续。"
    )
    static_fp = hashlib.sha256(json.dumps(
        [binding["name"], topic, binding["mode"], binding["role"], binding["revision"], conn_id or "", privacy],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    pending_sig = [pending["refs"], pending["changed_count"], pending["since_revision"]] if pending else None
    base = dict(static_fp=static_fp, version=version, file_stamp=file_stamp, sensitive=sens, pending=pending_sig)
    return dict(
        name=binding["name"], topic=topic, mode=binding["mode"], role=binding["role"],
        revision=binding["revision"], static_fp=static_fp, full=full,
        alert=alert, sens_alert=sens_alert, base=base,
    )


def ledger_route_delta(parts, wire, prior_base):
    """Send only changed dynamic signals on hot turns of the same native session and identity."""
    if not parts or "ledger-route" not in wire or not isinstance(prior_base, dict):
        return wire
    if prior_base.get("static_fp") != parts["static_fp"]:
        return wire
    cur = parts["base"]
    segments = [f"task_id={parts['topic']} 增量信号："]
    changed_state = False
    if cur["version"] != prior_base.get("version"):
        changed_state = True
        segments.append(f"最近确认写回版本 {cur['version']}。" if cur["version"] else "本地尚无写回回执。")
    if cur["file_stamp"] != prior_base.get("file_stamp") and cur["file_stamp"]:
        changed_state = True
        segments.append(f"任务文件标记 {cur['file_stamp']}。")
    if parts["sens_alert"]:
        segments.append(parts["sens_alert"])
    elif prior_base.get("sensitive"):
        segments.append("敏感路径提醒已解除。")
    if parts["alert"]:
        segments.append(parts["alert"])
    elif prior_base.get("pending"):
        segments.append("待补交接已核销。")
    if changed_state:
        segments.append("按需用 task_resume 核对变更（本地提示不可作审批或写依据，写冲突先重读）。")
    compact = "".join(segments)
    if len(segments) <= 1 or len(compact.encode("utf-8")) >= len(parts["full"].encode("utf-8")):
        return wire
    return dict(wire, **{"ledger-route": compact})


def development_route(project, host, task, *, stage=False, restricted=False, explicit=False,
                      isolated=False, cwd=None, files=None, shared=False, role=None, conn_id=""):
    parts = route_parts(project, host, task, stage=stage, restricted=restricted, explicit=explicit,
                        isolated=isolated, cwd=cwd, files=files, shared=shared, role=role, conn_id=conn_id)
    return parts["full"] if parts else ""


def _ledger_site(launcher, project):
    """Keep the workbench and the separate development project on their own builds."""
    app = Path(__file__).resolve().parents[2]
    if Path(project).resolve() == app and app == Path('E:\\模型工作台数据'):
        return app / ".runtime" / "handoff-ledger" / "pypi-0.4.0-32db801378ee" / "site"
    return launcher.parent / "isolated-r1" / "site"


def upstream_command(entry, key, host, policy):
    """Build upstream stdio (command, args) for mcp_relay according to trusted policy."""
    if not policy:
        return entry["command"], entry["args"]
    if entry.get("name") != "ledger_" + host or host not in center.HOSTS:
        raise ValueError("非法的 Ledger 中继策略")
    verified = verified_entry_any_project(entry, host)
    if policy == "shared":
        if verified:
            root, launcher, ledger_home = verified
            site = _ledger_site(launcher, root)
            if site.is_dir():
                return entry["command"], [
                    "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()),
                    "--serve-installed", str(launcher), str(root), str(ledger_home), "", host, "shared", "",
                ]
        return entry["command"], entry["args"]
    if policy.startswith("role:"):
        role = policy.removeprefix("role:")
        if not valid_role(role) or not verified:
            raise ValueError("持久角色要求已验证的本机 Handoff Ledger 服务")
        root, launcher, ledger_home = verified
        site = _ledger_site(launcher, root)
        if not site.is_dir():
            raise ValueError("缺少本机 isolated-r1 运行目录")
        roles_root = center.config_path(key).parent / "ledger-roles"
        return entry["command"], [
            "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()),
            "--serve-installed", str(launcher), str(root), str(ledger_home), str(roles_root), host, "role", role,
        ]
    raise ValueError("未知的 Ledger 中继策略")


def _serve_installed(argv):
    if len(argv) != 7:
        raise SystemExit("Expected 7 binding arguments")
    launcher_arg, project_arg, home_arg, roles_arg, host, mode, role = argv
    if host not in center.HOSTS or mode not in ("shared", "role"):
        raise SystemExit("Invalid host or mode")
    launcher = Path(launcher_arg).resolve()
    site = _ledger_site(launcher, project_arg)
    sys.path.insert(0, str(site))
    import handoff_ledger_mcp
    from handoff_ledger_mcp.context_archive import ContextArchive as _OrigArchive
    from handoff_ledger_mcp.exchange import Exchange
    from handoff_ledger_mcp.memory_flow import _unlinked
    import handoff_ledger_mcp.server as ledger_server

    if (handoff_ledger_mcp.__version__ != "0.4.0"
            or Path(handoff_ledger_mcp.__file__).resolve().parents[1] != site):
        raise SystemExit("Unexpected handoff-ledger installation")
    exchange = Exchange(project_arg)
    if mode == "shared":
        with tempfile.TemporaryDirectory(prefix="ledger-shared-") as tmp:
            ledger_server.serve(exchange, client=host, home=home_arg,
                                instance="shared-" + uuid4().hex, private_home=tmp)
        return
    if not valid_role(role) or not roles_arg:
        raise SystemExit("Invalid persistent role binding")
    roles_root = Path(roles_arg).absolute()
    _unlinked(roles_root)
    roles_root.mkdir(parents=True, exist_ok=True)
    # Only named private notes persist in roles_root; raw ContextArchive is isolated in a per-connection
    # TemporaryDirectory so raw archived text never persists across reconnections nor reads the shared archive.
    with tempfile.TemporaryDirectory(prefix="ledger-role-archive-") as tmp_archive:
        archive_dir = Path(tmp_archive)
        ledger_server.ContextArchive = lambda *_a, **_kw: _OrigArchive(archive_dir, memory_dir="archive")
        ledger_server.serve(exchange, client=host, home=home_arg, instance=role, private_home=roles_root)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--serve-installed":
        _serve_installed(sys.argv[2:])
    else:
        raise SystemExit(1)
