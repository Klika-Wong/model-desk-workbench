"""Offline report hub HTML generator using only the Python standard library.

Generates a single static, JS-free, external-resource-free HTML entry page
linking to local Token heatmap and optional quota snapshot reports inside an
explicitly specified existing absolute project directory.
"""

from __future__ import annotations

import argparse
import html
import os
import posixpath
from pathlib import Path
from urllib.parse import quote

__all__ = ["HubError", "render_hub", "write_hub", "main"]


class HubError(ValueError):
    """Raised when project, report, or output paths violate hub constraints."""


_FORBIDDEN_DIRS = frozenset({
    ".git", ".model-desk", ".env", ".workbench-review", ".workbuddy", ".codex",
    ".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".npm", ".config",
    ".cache", ".local", ".gnupg2", ".pki", ".vscode", ".idea",
    "secrets", "credentials", "private", "private_keys",
})
_SENSITIVE_MARKERS = (
    "credential", "secret", "token", "session", "apikey", "api_key",
    "private_key", "privatekey", "passwd", "password", "htpasswd", "netrc",
    "pgpass", "npmrc", "pypirc", "dockerconfig", "cookies",
)
_REPORT_EXTS = frozenset({".html", ".htm"})
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)


def _is_link(path: str) -> bool:
    if os.path.islink(path):
        return True
    is_junction = getattr(os.path, "isjunction", None)
    if is_junction is not None:
        try:
            if is_junction(path):
                return True
        except OSError:
            return True
    return False


def _has_forbidden_segment(path_text: str) -> bool:
    for part in path_text.replace("\\", "/").split("/"):
        if not part:
            continue
        folded = part.rstrip(". ").casefold()
        if folded in _FORBIDDEN_DIRS:
            return True
    return False


def _validate_report_name(path_text: str, label: str) -> None:
    parts = [p for p in path_text.replace("\\", "/").split("/") if p and p != "."]
    if not parts:
        raise HubError(f"{label} must name a file")
    for part in parts:
        if part != part.strip() or part.endswith((".", " ")):
            raise HubError(f"{label} segment has invalid trailing dot/space")
        folded = part.casefold()
        if folded in _FORBIDDEN_DIRS or folded in _RESERVED_NAMES:
            raise HubError(f"{label} references a protected path: {folded}")
    name = parts[-1].casefold()
    stem = name.split(".", 1)[0]
    if stem in _RESERVED_NAMES or name in _RESERVED_NAMES:
        raise HubError(f"{label} uses a reserved device name")
    flat = name.replace("-", "_").replace(" ", "_")
    if flat == "env" or flat.startswith("env.") or flat.endswith(".env") or ".env." in flat:
        raise HubError(f"{label} cannot use .env name")
    for marker in _SENSITIVE_MARKERS:
        if marker in flat:
            raise HubError(f"{label} cannot use sensitive file name")
    ext = os.path.splitext(name)[1]
    if ext not in _REPORT_EXTS:
        raise HubError(f"{label} must be an .html or .htm file")


def _ensure_no_link_chain(target: str, stop_at: str) -> None:
    """Reject symlinks/junctions at *target* and every ancestor up to *stop_at*."""
    cursor = os.path.abspath(target)
    stop_norm = os.path.normcase(os.path.abspath(stop_at))
    while True:
        if os.path.lexists(cursor) and _is_link(cursor):
            raise HubError("symbolic links and junctions are not allowed")
        if os.path.normcase(cursor) == stop_norm:
            break
        parent = os.path.dirname(cursor)
        if parent == cursor:
            break
        cursor = parent


def _resolve_project(project) -> str:
    if not isinstance(project, (str, os.PathLike)):
        raise HubError("project must be a path string or PathLike")
    try:
        raw = os.fspath(project)
    except TypeError:
        raise HubError("project must be a path") from None
    if isinstance(raw, bytes) or not raw or not raw.strip():
        raise HubError("project must be a non-empty text path")
    if not os.path.isabs(raw):
        raise HubError("project must be an explicit absolute path")
    if _has_forbidden_segment(raw):
        raise HubError("project path cannot reference .model-desk")
    if not os.path.lexists(raw) or _is_link(raw):
        raise HubError("project must exist and not be a symlink")
    if not os.path.isdir(raw):
        raise HubError("project must be an existing directory")
    resolved = os.path.realpath(raw)
    if _has_forbidden_segment(resolved):
        raise HubError("resolved project path cannot reference .model-desk")
    if not os.path.isdir(resolved):
        raise HubError("project must be an existing directory")
    return resolved


def _is_inside(child_real: str, root_real: str) -> bool:
    root_norm = os.path.normcase(root_real)
    child_norm = os.path.normcase(child_real)
    return child_norm != root_norm and child_norm.startswith(root_norm + os.sep)


def _resolve_report_file(project_real: str, report_path, label: str) -> str:
    if not isinstance(report_path, (str, os.PathLike)):
        raise HubError(f"{label} must be a path string or PathLike")
    try:
        raw = os.fspath(report_path)
    except TypeError:
        raise HubError(f"{label} must be a path") from None
    if isinstance(raw, bytes) or not raw or not raw.strip():
        raise HubError(f"{label} must be a non-empty text path")
    if _has_forbidden_segment(raw):
        raise HubError(f"{label} cannot reference protected directory")

    joined = raw if os.path.isabs(raw) else os.path.join(project_real, raw)
    lexical = os.path.abspath(joined)
    if not _is_inside(lexical, project_real):
        raise HubError(f"{label} must stay inside project")
    rel_lexical = os.path.relpath(lexical, project_real)
    _validate_report_name(rel_lexical, label)
    _ensure_no_link_chain(lexical, project_real)
    if not os.path.lexists(lexical) or not os.path.isfile(lexical):
        raise HubError(f"{label} must be an existing regular file")

    real = os.path.realpath(lexical)
    if not _is_inside(real, project_real):
        raise HubError(f"{label} escapes project")
    rel_real = os.path.relpath(real, project_real)
    _validate_report_name(rel_real, label)
    if not os.path.isfile(real):
        raise HubError(f"{label} must be an existing regular file")
    return real


def _resolve_output_file(project_real: str, output_path, input_reals: set[str]) -> str:
    if not isinstance(output_path, (str, os.PathLike)):
        raise HubError("output must be a path string or PathLike")
    try:
        raw = os.fspath(output_path)
    except TypeError:
        raise HubError("output must be a path") from None
    if isinstance(raw, bytes) or not raw or not raw.strip():
        raise HubError("output must be a non-empty text path")
    if _has_forbidden_segment(raw):
        raise HubError("output cannot reference protected directory")

    joined = raw if os.path.isabs(raw) else os.path.join(project_real, raw)
    lexical = os.path.abspath(joined)
    if not _is_inside(lexical, project_real):
        raise HubError("output must stay inside project")
    rel_lexical = os.path.relpath(lexical, project_real)
    _validate_report_name(rel_lexical, "output")
    _ensure_no_link_chain(lexical, project_real)
    if os.path.isdir(lexical):
        raise HubError("output cannot be a directory")

    real = os.path.realpath(lexical)
    if not _is_inside(real, project_real):
        raise HubError("output escapes project")
    rel_real = os.path.relpath(real, project_real)
    _validate_report_name(rel_real, "output")
    real_norm = os.path.normcase(real)
    for inp in input_reals:
        if real_norm == os.path.normcase(inp):
            raise HubError("output cannot overwrite input report")
        if os.path.lexists(real):
            try:
                if os.path.samefile(real, inp):
                    raise HubError("output cannot overwrite input report (same file)")
            except OSError:
                pass
    return real


def _safe_rel_href(target_real: str, base_dir: str) -> tuple[str, str]:
    """Return (escaped_href, escaped_display_text) for a relative link."""
    rel = os.path.relpath(target_real, base_dir).replace(os.sep, "/")
    rel_posix = posixpath.normpath(rel)
    encoded = "/".join(
        part if part in (".", "..") else quote(part, safe="")
        for part in rel_posix.split("/")
    )
    return html.escape(encoded, quote=True), html.escape(rel_posix, quote=True)


def render_hub(project, heatmap_path, quota_path=None, *, output_path=None) -> str:
    """Return a complete offline HTML hub page linking to local reports.

    Does not read or embed report HTML contents, launch external software,
    or emit external URLs/scripts.
    """
    project_real = _resolve_project(project)
    heatmap_real = _resolve_report_file(project_real, heatmap_path, "heatmap_path")
    quota_real = (
        _resolve_report_file(project_real, quota_path, "quota_path")
        if quota_path is not None
        else None
    )

    if output_path is not None:
        inputs = {heatmap_real} | ({quota_real} if quota_real else set())
        out_real = _resolve_output_file(project_real, output_path, inputs)
        base_dir = os.path.dirname(out_real)
    else:
        base_dir = project_real

    hm_href, hm_text = _safe_rel_href(heatmap_real, base_dir)
    if quota_real is not None:
        q_href, q_text = _safe_rel_href(quota_real, base_dir)
        quota_block = (
            f'<li><strong>额度快照报告：</strong>'
            f'<a href="{q_href}">{q_text}</a></li>'
        )
    else:
        quota_block = (
            '<li><strong>额度快照报告：</strong>'
            '<span>未提供（本次未传入额度快照文件）</span></li>'
        )

    proj_esc = html.escape(project_real, quote=True)
    return (
        '<!doctype html>'
        '<html lang="zh-CN">'
        '<head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>本地协作报告入口</title>'
        '<style>'
        'body{font:15px/1.6 system-ui,sans-serif;background:#101820;color:#e8edf2;'
        'max-width:860px;margin:0 auto;padding:24px}'
        'h1,h2{color:#f4f7fa}section{border:1px solid #31404e;border-radius:8px;'
        'padding:16px 20px;margin:16px 0;background:#16212b}'
        'a{color:#5ad2ae;word-break:break-all}code{background:#0c1319;padding:2px 6px;'
        'border-radius:4px}small,.muted{color:#b4c2ce}'
        '</style>'
        '</head>'
        '<body>'
        '<h1>本地协作报告入口</h1>'
        f'<p>项目目录：<code>{proj_esc}</code></p>'
        '<section>'
        '<h2>报告导航</h2>'
        '<ul>'
        f'<li><strong>Token 热力图：</strong><a href="{hm_href}">{hm_text}</a></li>'
        f'{quota_block}'
        '</ul>'
        '</section>'
        '<section>'
        '<h2>数据口径说明（实测 / 估算 / 未知）</h2>'
        '<ul>'
        '<li><strong>实测（actual）：</strong>来自工具或脚本明确记录的真实消耗与观测结果。</li>'
        '<li><strong>估算（estimated）：</strong>基于局部规则或上下文长度做的近似估算，不等同实际账单或平台扣费。</li>'
        '<li><strong>未知（unknown）：</strong>缺少可靠信号时保持未知，绝不换算为 0、无限或实测值。</li>'
        '</ul>'
        '</section>'
        '<section>'
        '<h2>Antigravity 内切换模型（人工步骤）</h2>'
        '<p class="muted"><strong>状态提示：尚未确认切换结果。</strong>'
        '本页面为纯静态离线入口，不提供、也不会伪造一键自动切换或自动启动外部软件。</p>'
        '<ol>'
        '<li>先查看上方 Token 热力图（仅核对已观测到的输入/输出/推理/缓存 Token、耗时与请求数等实际支持指标）与额度快照（若有）；热力图不包含上下文负载，缺失上下文信息时保持未知。</li>'
        '<li>若需切换，先在当前任务检查点保存进度并暂停，避免中断未落盘写入。</li>'
        '<li>切回 Antigravity 客户端界面，由人工手动选择目标模型与思考档次。</li>'
        '<li>回到协作工作区核对项目身份、目标与产物哈希后再继续执行，并记录实际切换结果。</li>'
        '</ol>'
        '</section>'
        '<small>离线脚本生成；仅包含相对链接，未读取或嵌入报告正文，无外部资源或脚本。</small>'
        '</body>'
        '</html>'
    )


def write_hub(project, heatmap_path, output_path, quota_path=None) -> str:
    """Validate paths, render hub HTML, and write it to *output_path*."""
    project_real = _resolve_project(project)
    heatmap_real = _resolve_report_file(project_real, heatmap_path, "heatmap_path")
    quota_real = (
        _resolve_report_file(project_real, quota_path, "quota_path")
        if quota_path is not None
        else None
    )
    inputs = {heatmap_real} | ({quota_real} if quota_real else set())
    out_real = _resolve_output_file(project_real, output_path, inputs)
    content = render_hub(
        project_real,
        heatmap_real,
        quota_real,
        output_path=out_real,
    )
    parent = os.path.dirname(out_real)
    os.makedirs(parent, exist_ok=True)
    Path(out_real).write_text(content, encoding="utf-8")
    return out_real


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Explicit existing absolute project directory")
    parser.add_argument("--heatmap", required=True, help="Path to Token heatmap HTML inside project")
    parser.add_argument("--quota", default=None, help="Optional path to quota snapshot HTML inside project")
    parser.add_argument("--output", required=True, help="Output hub HTML path inside project")
    args = parser.parse_args(argv)
    try:
        write_hub(args.project, args.heatmap, args.output, quota_path=args.quota)
    except (HubError, OSError) as exc:
        parser.exit(2, f"Invalid hub arguments: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
