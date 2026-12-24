"""Project-local model cards, workflow settings, and WorkBuddy catalog discovery."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile

import model_strength_switch as mss
from pool_files import atomic_text, pool_guard, pool_writer

__all__ = ["ModelCardsStore", "refresh_workbuddy_catalog_standalone"]

DEFAULT_WORKFLOW = {
    "version": 2,
    "enabled": True,
    "paid_allowed": True,
    "enforce_paid_budget": False,
    "v6_only_isolated": False,
    "enforce_model_call_limit": False,
    "task_budget_cny": 1.0,
    "daily_budget_cny": 5.0,
    "max_model_calls": 6,
    "model_scope": "all",
}

# Seed cards are templates only. They must never be presented as models from a
# verified WorkBuddy directory; that truth lives in workbuddy.json["models"].
SEED_CARD_IDS = frozenset({
    "wb-dsv4pro", "wb-hy4flash", "wb-dsv41flash",
    "cx-astra", "oc-dsv41flash", "local-ds7b",
})


class ModelCardsStore:
    """Manages `.workbench/models.json`, `.workbench/workflow.json`, and `.workbench/workbuddy.json`."""

    def __init__(self, project, *, initialize=True):
        self.project = Path(project).resolve(strict=True)
        self.wb_dir = self.project / ".workbench"
        self.wb_dir.mkdir(exist_ok=True)
        self.models_file = self.wb_dir / "models.json"
        self.workflow_file = self.wb_dir / "workflow.json"
        self.wb_cfg_file = self.wb_dir / "workbuddy.json"
        if initialize and not all(path.exists() for path in (self.models_file, self.workflow_file, self.wb_cfg_file)):
            with pool_guard(self.project):
                self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        if not self.workflow_file.exists():
            atomic_text(self.workflow_file, json.dumps(DEFAULT_WORKFLOW, ensure_ascii=False, indent=2))
        if not self.wb_cfg_file.exists():
            atomic_text(self.wb_cfg_file,
                json.dumps({"home": "", "profile": str(Path.home() / ".workbuddy"), "models": []}, ensure_ascii=False, indent=2),
            )
        if not self.models_file.exists():
            seed = {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "cards": [
                    {"id": "wb-dsv4pro", "host": "workbuddy", "model": "deepseek-v4-pro", "tier": "flagship", "default_effort": "high", "enabled": True},
                    {"id": "wb-hy4flash", "host": "workbuddy", "model": "hy4flash", "tier": "fast", "default_effort": "enabled", "enabled": True},
                    {"id": "wb-dsv41flash", "host": "workbuddy", "model": "deepseek-v4.1-flash", "tier": "fast", "default_effort": "enabled", "enabled": True},
                    {"id": "cx-astra", "host": "codex", "model": "gpt-6-astra", "tier": "flagship", "default_effort": "medium", "enabled": True},
                    {"id": "oc-dsv41flash", "host": "opencode", "model": "opencode-go/deepseek-v4.1-flash", "tier": "fast", "default_effort": "medium", "enabled": True},
                    {"id": "local-ds7b", "host": "local", "model": "ds7b-fast:latest", "tier": "local", "default_effort": "default", "enabled": True},
                ],
            }
            atomic_text(self.models_file, json.dumps(seed, ensure_ascii=False, indent=2))

    def list_cards(self) -> list[dict]:
        data = json.loads(self.models_file.read_text(encoding="utf-8"))
        return list(data.get("cards") or [])

    @pool_writer
    def upsert_card(self, card: dict) -> list[dict]:
        if not isinstance(card, dict):
            raise ValueError("model card must be an object")
        cid = str(card.get("id") or f"{card.get('host','custom')}-{card.get('model','m')}")
        if not cid.strip() or not str(card.get("host") or "").strip() or not str(card.get("model") or "").strip():
            raise ValueError("model card requires id, host and model")
        if type(card.get("enabled", True)) is not bool:
            raise ValueError("model card enabled must be a boolean")
        data = json.loads(self.models_file.read_text(encoding="utf-8"))
        cards = list(data.get("cards") or [])
        clean = {
            "id": cid,
            "host": str(card.get("host") or "api"),
            "model": str(card.get("model") or ""),
            "tier": str(card.get("tier") or "standard"),
            "default_effort": str(card.get("default_effort") or "default"),
            "enabled": bool(card.get("enabled", True)),
        }
        replaced = False
        for i, existing in enumerate(cards):
            if existing.get("id") == cid:
                cards[i] = clean
                replaced = True
                break
        if not replaced:
            cards.append(clean)
        data["cards"] = cards
        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        atomic_text(self.models_file, json.dumps(data, ensure_ascii=False, indent=2))
        return cards

    @pool_writer
    def set_card_enabled(self, card_id: str, enabled: bool) -> list[dict]:
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        data = json.loads(self.models_file.read_text(encoding="utf-8"))
        for card in data.get("cards") or []:
            if card.get("id") == card_id:
                card["enabled"] = enabled
                data["updated_at"] = datetime.now(timezone.utc).isoformat()
                atomic_text(self.models_file, json.dumps(data, ensure_ascii=False, indent=2))
                return list(data["cards"])
        raise KeyError(card_id)

    def get_workflow_settings(self) -> dict:
        value = json.loads(self.workflow_file.read_text(encoding="utf-8"))
        value.setdefault("v6_only_isolated", False)
        if type(value["v6_only_isolated"]) is not bool:
            raise ValueError("任务进程隔离门禁须为布尔值")
        return value

    @pool_writer
    def save_workflow_settings(self, settings: dict) -> dict:
        """Validate known keys/types before persisting; reject unknown fields."""
        if not isinstance(settings, dict):
            raise ValueError("workflow settings must be an object")
        current = self.get_workflow_settings()
        unknown = set(settings) - set(current)
        if unknown:
            raise ValueError("unknown workflow setting keys")
        for key, value in settings.items():
            expected = DEFAULT_WORKFLOW.get(key, current[key])
            if type(expected) is bool:
                if type(value) is not bool:
                    raise ValueError(f"{key} must be boolean")
            elif type(expected) is int:
                if type(value) is not int or value < 0:
                    raise ValueError(f"{key} must be a nonnegative integer")
            elif type(expected) is float:
                if type(value) not in (int, float) or value < 0:
                    raise ValueError(f"{key} must be a nonnegative number")
            elif type(expected) is str:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{key} must be a nonempty string")
                if key == "model_scope" and value not in ("all", "paid_only"):
                    raise ValueError("model_scope must be all or paid_only")
        merged = dict(current, **settings)
        atomic_text(self.workflow_file, json.dumps(merged, ensure_ascii=False, indent=2))
        return merged

    def get_workbuddy_config(self) -> dict:
        return json.loads(self.wb_cfg_file.read_text(encoding="utf-8"))

    def list_refreshed_workbuddy_models(self) -> list[str]:
        """Only models from the last saved real catalog, deduplicated and ordered.

        An empty or missing catalog yields an empty list. Seed/template cards
        are never folded in here.
        """
        cfg = self.get_workbuddy_config()
        models = cfg.get("models") or []
        if not isinstance(models, list):
            return []
        seen: set[str] = set()
        ordered: list[str] = []
        for item in models:
            if not isinstance(item, str) or not item.strip() or item in seen:
                continue
            seen.add(item)
            ordered.append(item)
        return ordered

    def list_confirmed_models(self, host: str) -> list[str]:
        """Enabled, non-template model cards for a host (explicit card identity)."""
        wanted = str(host).casefold()
        result: list[str] = []
        for card in self.list_cards():
            if str(card.get("host", "")).casefold() != wanted:
                continue
            if card.get("id") in SEED_CARD_IDS:
                continue
            if not card.get("enabled", True):
                continue
            model = str(card.get("model") or "").strip()
            if model and model not in result:
                result.append(model)
        return result

    @pool_writer
    def save_workbuddy_catalog(self, catalog_info: dict) -> None:
        cfg = self.get_workbuddy_config()
        cfg.update(catalog_info)
        cfg["updated_at"] = datetime.now(timezone.utc).isoformat()
        atomic_text(self.wb_cfg_file, json.dumps(cfg, ensure_ascii=False, indent=2))


def refresh_workbuddy_catalog_standalone(wb_home: str, wb_profile: str) -> dict:
    """Zero-token standalone ACP handshake with WorkBuddy to refresh models & thought_level."""
    from workbuddy_executor import installation_layout
    layout = installation_layout(wb_home)
    exe, cli = layout.executable, layout.cli
    profile = Path(wb_profile).resolve(strict=True)

    pre = mss.discover_workbuddy_models(str(profile), None)
    env = {
        k: v for k, v in os.environ.items()
        if not any(tok in k.upper() for tok in ("TOKEN", "SECRET", "API_KEY", "ELECTRON", "NODE_"))
    }
    env.update({
        "CODEBUDDY_CONFIG_DIR": str(profile),
        "WORKBUDDY_CONFIG_DIR": str(profile),
        "ELECTRON_RUN_AS_NODE": "1",
        "CODEBUDDY_FORCE_LITE_WB_BUNDLE": "1",
        "CODEBUDDY_DISABLE_COMPILE_CACHE": "1",
        "DISABLE_TELEMETRY": "1",
        "CODEBUDDY_DISABLE_IDE": "1",
        "SERVER__PORT": "0",
        "SERVER__HOST": "127.0.0.1",
    })
    if pre.get("acc_product_config_path"):
        env["ACC_PRODUCT_CONFIG_PATH"] = pre["acc_product_config_path"]

    args = [
        str(exe), str(cli), "--serve", "--acp", "--no-session-persistence",
        "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
    ]
    with tempfile.TemporaryDirectory(prefix="wb-c-catalog-") as tmp:
        proc = subprocess.Popen(
            args,
            cwd=tmp,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

        def _rpc(req_id: int, method: str, params: dict) -> dict:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("WorkBuddy ACP closed unexpectedly")
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("id") == req_id:
                    return msg.get("result") or {}

        try:
            _rpc(1, "initialize", {
                "protocolVersion": 1,
                "clientInfo": {"name": "c-workbench-catalog", "version": "2.3"},
                "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False},
            })
            session_res = _rpc(2, "session/new", {"cwd": tmp, "mcpServers": []})
            parsed = mss.discover_workbuddy_models(str(profile), session_res)
            return parsed
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
