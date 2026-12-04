"""Host-specific switch plans; no native host operations are executed here."""
from pathlib import Path
import re

TIERS = ("flagship", "standard", "fast", "local")
EFFORTS = ("default", "off", "low", "medium", "high", "xhigh")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,199}")


class StrengthSwitchError(ValueError):
    pass


def _role(role):
    if role not in ("brain", "worker"):
        raise StrengthSwitchError("role must be brain or worker")


def recommend_strength(role: str, task_kind: str, risk: str) -> dict:
    _role(role)
    if risk not in ("low", "high") or not isinstance(task_kind, str) or not task_kind.strip():
        raise StrengthSwitchError("nonempty task_kind and low/high risk required")
    kind = task_kind.lower()
    if risk == "high" or any(word in kind for word in ("architect", "adjudicat", "arbitrat", "decision", "架构", "裁决", "高风险")):
        tier, effort, reason = "flagship", "high", "架构、裁决或高风险任务需要更强推理。"
    elif any(word in kind for word in ("status", "inspect", "mechanical", "check", "巡检", "机械", "状态")):
        tier, effort, reason = ("standard" if role == "brain" else "fast"), "low", "状态巡检与机械核对采用低推理档次。"
    else:
        tier, effort, reason = "standard", "medium", "常规实现与复审采用标准能力和中等推理。"
    return dict(role=role, tier=tier, effort=effort, reason=reason)


def workbuddy_thought_level(effort: str) -> str:
    """Map an effort to the only native WorkBuddy values; never downgrade silently."""
    if effort == "enabled":
        return "enabled"
    if effort not in EFFORTS:
        raise StrengthSwitchError("unsupported effort")
    if effort in ("off", "low"):
        raise StrengthSwitchError("WorkBuddy native thought_level only exposes enabled/high")
    return "high" if effort in ("high", "xhigh") else "enabled"


def build_switch_spec(host: str, role: str, model: str, effort: str = "default",
                      checkpoint_sha256: str | None = None) -> dict:
    _role(role)
    if effort not in EFFORTS and not (host == "workbuddy" and effort == "enabled"):
        raise StrengthSwitchError("unsupported effort")
    manual_model = (host in ("antigravity", "gemini-desktop") and isinstance(model, str)
                    and 0 < len(model) <= 200 and model.strip()
                    and all(char.isprintable() for char in model))
    if not isinstance(model, str) or not (_MODEL.fullmatch(model) or manual_model):
        raise StrengthSwitchError("unsafe model ID")
    result = dict(host=host, role=role, model=model, effort=effort)
    if host == "codex":
        if effort == "off":
            raise StrengthSwitchError("codex CLI does not support off effort")
        args = ["-c", f'model="{model}"']
        if effort != "default":
            args += ["-c", f'model_reasoning_effort="{effort}"']
        return dict(result, mode="auto_cli", cli_args=args)
    if host == "opencode":
        args = ["-m", f"{model}#{effort}" if effort not in ("default", "off") else model]
        if effort in ("medium", "high", "xhigh"):
            args += ["--thinking"]
        return dict(result, mode="auto_cli", cli_args=args)
    if host == "workbuddy":
        return dict(result, mode="auto_acp", acp_options=[
            {"configId": "model", "value": model},
            {"configId": "thought_level", "value": workbuddy_thought_level(effort)}])
    if host == "api":
        payload = dict(model=model, thinking={"type": "disabled" if effort == "off" else "enabled"})
        if effort not in ("default", "off"):
            payload["reasoning_effort"] = effort
        return dict(result, mode="auto_api", api_payload=payload)
    if host == "gemini":
        return dict(result, mode="auto_cli", cli_args=["-m", model])
    if host == "gemini-desktop":
        if not isinstance(checkpoint_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", checkpoint_sha256):
            raise StrengthSwitchError("64 lowercase hex checkpoint_sha256 required")
        return dict(result, mode="manual_guided", checkpoint_sha256=checkpoint_sha256,
                    confirmed=False, steps=[
                        f"核对检查点 {checkpoint_sha256} 并保存当前交接。",
                        f"在 Gemini Windows 桌面端切换至模型 {model}（思考档次 {effort}）。",
                        "人工确认后继续。"])
    if host == "antigravity":
        if not isinstance(checkpoint_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", checkpoint_sha256):
            raise StrengthSwitchError("64 lowercase hex checkpoint_sha256 required")
        return dict(result, mode="manual_guided", checkpoint_sha256=checkpoint_sha256,
                    confirmed=False, steps=[
                        f"核对检查点 {checkpoint_sha256} 并保存当前交接。",
                        f"在原生界面左下角将目标模型切换为 {model}。",
                        f"在原生界面左下角将思考档次切换为 {effort}；若无该档次，停止并报告。",
                        "同时核对模型与思考档次，人工确认后继续。"])
    raise StrengthSwitchError("unsupported host")


def discover_workbuddy_models(wb_profile: str, raw_acp_session_result: dict | None = None) -> dict:
    # Only inspect names and metadata: cache contents may include credentials.
    candidates = [p for p in (Path(wb_profile) / "cache").glob("acc-product-config-v3*.json")
                  if not p.is_symlink() and p.is_file()]
    latest = max(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name), default=None)
    result = dict(acc_product_config_path=str(latest) if latest else None,
                  models=[], filtered_out=[], thought_level=[], context_window=[])
    raw = raw_acp_session_result or {}
    if not isinstance(raw, dict):
        raise StrengthSwitchError("ACP session result must be a dictionary")
    available = raw.get("models", {})
    available = available.get("availableModels", []) if isinstance(available, dict) else []
    items = list(available) if isinstance(available, list) else []
    for config in raw.get("configOptions", []):
        if not isinstance(config, dict):
            continue
        options = config.get("options", [])
        if not isinstance(options, list):
            continue
        if config.get("id") == "model":
            items.extend(options)
        elif config.get("id") in ("thought_level", "context_window"):
            result[config["id"]] = [o.get("value") if isinstance(o, dict) else o for o in options]
    for item in items:
        model = item.get("modelId", item.get("value", item.get("id"))) if isinstance(item, dict) else item
        if not isinstance(model, str) or not _MODEL.fullmatch(model):
            result["filtered_out"].append(model)
        elif model not in result["models"]:
            result["models"].append(model)
    return result
