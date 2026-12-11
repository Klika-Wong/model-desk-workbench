"""Expose Antigravity routing through the installed Magpie CLI without returning credentials."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from first_use import settings_dir, write_json


def _command(*args):
    exe = settings_dir() / "magpie.exe"
    if not exe.is_file():
        raise ValueError("本机尚未安装 Magpie")
    from first_use import proxy_env
    result = subprocess.run([str(exe), *args], env=proxy_env(), capture_output=True, encoding="utf8", errors="replace",
                            timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("Magpie 未完成此操作，请检查本机网关")
    return result.stdout


def _model_configs():
    return (Path.home()/".gemini/config/config.json", Path.home()/".antigravity/settings.json")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def _overrides(config):
    models = config.get("models") or {}
    result = {}
    for field in ("listSource", "defaultModelId"):
        if isinstance(models, dict) and field in models:
            result[field] = models[field]
        flat = "models." + field
        if flat in config:
            result[flat] = config[flat]
    return result


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _remember_new(before, previous_record):
    record = {}
    for file, previous in zip(_model_configs(), before):
        record[file.name] = {key: _fingerprint(value) for key, value in _overrides(_read(file)).items()
                             if key not in previous or previous_record.get(file.name, {}).get(key) == _fingerprint(previous[key])}
    write_json(settings_dir()/"antigravity-route-fields.json", record)


def _restore_new_fields():
    record = _read(settings_dir()/"antigravity-route-fields.json")
    for file in _model_configs():
        config = _read(file)
        changed = False
        overrides = _overrides(config)
        for key, expected in record.get(file.name, {}).items():
            if key not in overrides or _fingerprint(overrides[key]) != expected:
                continue
            if key in ("listSource", "defaultModelId"):
                del config["models"][key]
            elif key in ("models.listSource", "models.defaultModelId"):
                del config[key]
            else:
                continue
            changed = True
        if changed:
            write_json(file, config)


def route_state():
    path = Path.home()/".gemini/config/config.json"
    config = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    external = bool(os.getenv("AGY_LLM_GATEWAY_URL"))
    gateway = config.get("gateway") or {}
    applied = Path.home()/".config/magpie/applied.json"
    owned = applied.is_file() and "antigravity" in json.loads(applied.read_text(encoding="utf-8-sig"))
    return dict(gateway=external or bool(gateway.get("enabled")), managed=bool(owned), external=external,
                available=(settings_dir()/"magpie.exe").is_file(),
                catalog_override=any("3425" in str(v) for f in _model_configs()
                                     for k,v in _overrides(_read(f)).items() if k.endswith("listSource")))


CLIENTS = {"antigravity":"Antigravity", "claude":"Claude Code", "claude-desktop":"Claude Desktop",
           "codebuddy":"CodeBuddy", "codex":"Codex", "dsh":"DeepSeek Harness", "gemini":"Gemini CLI",
           "opencode":"OpenCode", "vscode":"VS Code", "workbuddy":"WorkBuddy"}

def client_routes():
    applied = _read(Path.home()/".config/magpie/applied.json")
    return dict(available=(settings_dir()/"magpie.exe").is_file(), clients=[
        dict(id=key, name=name, managed=key in applied) for key,name in CLIENTS.items()])

def known_client(client):
    if not isinstance(client,str) or client not in CLIENTS:
        raise ValueError("请选择已支持的客户端")
    return client

def apply_client(client, model):
    client = known_client(client)
    if client == "antigravity":
        switch_route(model)
    elif model is None:
        if client in _read(Path.home()/".config/magpie/applied.json"):
            _command(client,"disconnect")
    else:
        if not isinstance(model,str) or model not in route_models(client):
            raise ValueError("请选择兼容目录内的型号")
        from magpie_offline import start_compatible_service
        start_compatible_service()
        _command(client,model)
    result = client_routes()
    if next(row["managed"] for row in result["clients"] if row["id"]==client) != (model is not None):
        raise ValueError("客户端尚未确认线路变更")
    return result

def route_models(client="antigravity"):
    rows = _command("models", known_client(client)).splitlines()
    return list(dict.fromkeys(row.split()[0] for row in rows if row.strip()
                              and re.fullmatch(r"[\w.-]+/[\w./:-]+", row.split()[0])))


def switch_route(model):
    state = route_state()
    if state["external"] or (state["gateway"] and not state["managed"]):
        raise ValueError("当前线路由外部配置管理，请在原客户端调整")
    if model is None and state["managed"]:
        _command("antigravity", "disconnect")
        _restore_new_fields()
    elif model is not None:
        if model not in route_models():
            raise ValueError("请选择当前 Magpie 目录中的型号")
        before = [_overrides(_read(path)) for path in _model_configs()]
        record = _read(settings_dir()/"antigravity-route-fields.json") if state["managed"] else {}
        from magpie_offline import start_compatible_service
        start_compatible_service()
        _command("antigravity", model)
        _remember_new(before, record)
    state = route_state()
    if state["gateway"] != (model is not None) or (model is None and state["catalog_override"]):
        raise ValueError("配置已提交，但尚未观测到所选线路")
    return state

