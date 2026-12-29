"""Project-scoped Claude Code registration and a metadata-only Desktop gateway check."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import UUID

_WINDOWS = os.name == "nt"


def register_projects(root, projects, *, stopped=None):
    projects = list(dict.fromkeys(map(Path, projects)))
    if not _WINDOWS:
        return {str(project): "unsupported_platform" for project in projects}
    cli = shutil.which("claude.exe")
    if not cli and shutil.which("claude.cmd"):
        cli = Path(shutil.which("claude.cmd")).parent / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"
    if not cli or not Path(cli).is_file():
        embedded = Path(os.environ.get("LOCALAPPDATA", "")) / "Claude-3p/claude-code"
        cli = max(embedded.glob("*/*/claude.exe"), key=lambda p: p.stat().st_mtime, default=None)
    if not cli or not Path(cli).is_file():
        return {str(project): "cli_missing" for project in projects}
    core = Path(__file__).resolve().parent
    python = Path(root) / ".runtime/venv/Scripts/python.exe"
    status = {}
    config_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home())
    try:
        configured = json.loads((config_dir / ".claude.json").read_bytes()).get("projects", {})
        if not isinstance(configured, dict):
            raise ValueError("Invalid project registry")
        configured = {Path(key): entry for key, entry in configured.items()}
    except FileNotFoundError:
        configured = {}
    except (OSError, ValueError, AttributeError):
        # A partially written registry must not trigger a batch of CLI writes.
        return {str(project): "configuration_unreadable" for project in projects}
    for project in projects:
        if stopped and stopped():
            break
        args = [str(cli), "mcp", "add", "--scope", "local", "personal-workbench", "--",
                str(python), str(core / "project_connector.py"), "--project", str(project),
                "serve", "--agent", "claude-code"]
        try:
            current = configured.get(project.resolve(), {}).get("mcpServers", {}).get("personal-workbench")
        except (OSError, RuntimeError, AttributeError):
            status[str(project)] = "configuration_unreadable"
            continue
        if current is not None:
            matches = (isinstance(current, dict) and current.get("command") == str(python)
                       and current.get("args") == args[-6:])
            status[str(project)] = "existing" if matches else "name_conflict"
            continue
        try:
            result = subprocess.run(args, cwd=project, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            status[str(project)] = ("registered" if result.returncode == 0 else
                                    "name_conflict" if b"already exists" in result.stderr.lower() else "registration_failed")
        except (OSError, subprocess.TimeoutExpired):
            status[str(project)] = "registration_failed"
    return status


def desktop_gateway():
    """Read only the WorkBuddy profile. Never forward Desktop credentials or invoke inference."""
    if not _WINDOWS:
        return {"state": "unsupported_platform"}
    import httpx
    import pywintypes
    from win32com.shell import shell, shellcon
    try:
        local = os.environ.get("LOCALAPPDATA") or shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0)
        lib = Path(local) / "Claude-3p/configLibrary"
        meta = json.loads((lib / "_meta.json").read_bytes())
        entry = next((e for e in meta["entries"] if e["name"] == "WorkBuddy"), None)
        if not entry:
            return {"state": "profile_missing"}
        profile = json.loads((lib / (str(UUID(entry["id"])) + ".json")).read_bytes())
        selected = entry["id"] == meta.get("appliedId")
        address = profile.get("inferenceGatewayBaseUrl")
        if not address:
            return {"state": "gateway_url_missing", "selected": selected}
        from workbuddy_gateway import BASE, relay_key
        local = address.rstrip("/") == BASE
        if not local:
            return {"state": "offline_policy", "selected": selected, "inference_verified": False}
        with httpx.Client(trust_env=False, timeout=2.0, follow_redirects=False) as client:
            response = client.get(address.rstrip("/") + "/v1/models",
                                  headers={"x-api-key": relay_key()} if local else {})
        if response.status_code == 503 and response.headers.get("x-workbench-state") == "offline_policy":
            return {"state": "offline_policy", "gateway_reachable": True, "selected": selected,
                    "inference_verified": False}
        if response.status_code in (401, 403):
            return {"state": "authentication_required", "selected": selected}
        if response.status_code != 200:
            return {"state": "catalog_unverified", "http_status": response.status_code, "selected": selected}
        advertised = {item["id"] for item in response.json()["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)}
        if not advertised:
            return {"state": "no_models", "gateway_reachable": True, "selected": selected,
                    "model_count": 0, "inference_verified": False}
        entries = profile.get("inferenceModels", [])
        first = entries[0] if entries else None
        model = first.get("name") if isinstance(first, dict) else first
        return {"state": "catalog_reachable", "selected": selected,
                "default_model": model if model in advertised else None, "inference_verified": False}
    except httpx.RequestError:
        return {"state": "gateway_unreachable"}
    except pywintypes.error:
        return {"state": "authentication_required"}
    except (OSError, TypeError, KeyError, ValueError, AttributeError):
        return {"state": "configuration_or_catalog_unreadable"}
