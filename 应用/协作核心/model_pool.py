"""Unified model pool: durable candidate data shared by WorkBuddy panels.

Read-only contract data, not a dispatcher. It never probes a provider, never
guesses quota, and never stores credentials. Only the fixed contract keys are
accepted; any extra key (including token/password/cookie lookalikes) is
rejected before the file is written.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path

__all__ = ["ModelPoolStore", "POOL_FIELDS", "QUOTA_STATUSES"]

POOL_FIELDS = (
    "id", "project", "host", "native_model", "account_ref", "enabled",
    "priority", "capabilities", "quota_status", "quota_source", "quota_updated_at",
)
QUOTA_STATUSES = ("available", "exhausted", "unknown")

# Normalized forms of credential-like key names. Underscores, hyphens and case
# are ignored so api_key / API-Key / apikey all collapse to the same token.
_SENSITIVE_KEY_PARTS = (
    "token", "password", "passwd", "cookie", "secret", "apikey",
    "authorization", "bearer", "session", "credential",
)


def _normalized_key(key) -> str:
    return "".join(ch for ch in str(key).lower() if ch.isalnum())


def _assert_no_credential_keys(node, path: str = "capabilities") -> None:
    """Reject credential-like keys anywhere in a nested dict/list structure."""
    if isinstance(node, dict):
        for key, value in node.items():
            normalized = _normalized_key(key)
            if any(part in normalized for part in _SENSITIVE_KEY_PARTS):
                raise ValueError(f"{path} contains a credential-like key")
            _assert_no_credential_keys(value, f"{path}.{key}")
    elif isinstance(node, (list, tuple)):
        for index, value in enumerate(node):
            _assert_no_credential_keys(value, f"{path}[{index}]")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _nonempty_str(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value.strip()


class ModelPoolStore:
    """Persists `<project>/.workbench/model_pool.json` for one project only."""

    def __init__(self, project_root):
        self.project = Path(project_root).resolve(strict=True)
        self.wb_dir = self.project / ".workbench"
        self.wb_dir.mkdir(exist_ok=True)
        self.pool_file = self.wb_dir / "model_pool.json"

    def _read(self) -> dict:
        if not self.pool_file.exists():
            return {"version": 1, "updated_at": None, "entries": []}
        data = json.loads(self.pool_file.read_text(encoding="utf-8"))
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise ValueError("model pool file has no entries list")
        # Read path is validated too: a file planted with nested credentials
        # must never be returned to callers, not even for a later overwrite.
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("model pool entry must be an object")
            _assert_no_credential_keys(entry.get("capabilities", {}))
        return data

    def _write(self, data: dict) -> None:
        data["version"] = 1
        data["updated_at"] = _utc_now()
        tmp = self.pool_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.pool_file)

    def list_entries(self) -> list[dict]:
        """Return copies with the full contract, so callers cannot mutate the store."""
        return [dict(entry) for entry in self._read()["entries"]]

    def upsert_entry(self, entry: dict) -> list[dict]:
        """Create or merge one entry. Unknown keys are rejected before any write.

        `native_model` is the model actually selected in the host; `account_ref`
        is an opaque reference, never a credential. Quota stays `unknown` unless
        a caller supplies verified provenance.
        """
        if not isinstance(entry, dict):
            raise ValueError("pool entry must be an object")
        unknown = set(entry) - set(POOL_FIELDS)
        if unknown:
            raise ValueError("pool entry contains unsupported fields")
        entry_id = _nonempty_str(entry.get("id"), "id")
        if "project" in entry and entry["project"] != str(self.project):
            raise ValueError("pool entry belongs to another project")

        data = self._read()
        entries = data["entries"]
        index = next((i for i, e in enumerate(entries) if e.get("id") == entry_id), None)
        base = dict(entries[index]) if index is not None else {
            "id": entry_id,
            "project": str(self.project),
            "host": None,
            "native_model": None,
            "account_ref": "unspecified",
            "enabled": True,
            "priority": 0,
            "capabilities": {},
            "quota_status": "unknown",
            "quota_source": "unspecified",
            "quota_updated_at": "",
        }
        base.update(entry)
        base["id"] = entry_id
        base["project"] = str(self.project)

        _nonempty_str(base.get("host"), "host")
        _nonempty_str(base.get("native_model"), "native_model")
        _nonempty_str(base.get("account_ref"), "account_ref")
        if type(base.get("enabled")) is not bool:
            raise ValueError("enabled must be a boolean")
        if type(base.get("priority")) is not int:
            raise ValueError("priority must be an integer")
        if not isinstance(base.get("capabilities"), dict):
            raise ValueError("capabilities must be an object")
        # Validate nested structure before any write; rejection leaves the
        # original file untouched (the tmp file is only created in _write).
        _assert_no_credential_keys(base["capabilities"])
        if base.get("quota_status") not in QUOTA_STATUSES:
            raise ValueError("quota_status must be available, exhausted, or unknown")
        for field in ("quota_source", "quota_updated_at"):
            if not isinstance(base.get(field), str):
                raise ValueError(f"{field} must be a string")

        clean = {field: base[field] for field in POOL_FIELDS}
        if index is None:
            entries.append(clean)
        else:
            entries[index] = clean
        self._write(data)
        return self.list_entries()

    def set_enabled(self, entry_id: str, enabled: bool) -> list[dict]:
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        data = self._read()
        for entry in data["entries"]:
            if entry.get("id") == entry_id:
                entry["enabled"] = enabled
                self._write(data)
                return self.list_entries()
        raise KeyError(entry_id)

    def list_ordered_candidates(self, host: str | None = None) -> list[dict]:
        """Enabled entries only, highest priority first, id as a stable tie-break.

        Unknown quota is returned as `unknown`. It is never converted to zero,
        "sufficient", or an implied available balance.
        """
        entries = self.list_entries()
        if host is not None:
            wanted = str(host).casefold()
            entries = [e for e in entries if str(e.get("host", "")).casefold() == wanted]
        enabled = [e for e in entries if e.get("enabled") is True]
        return sorted(enabled, key=lambda e: (-e["priority"], e["id"]))
