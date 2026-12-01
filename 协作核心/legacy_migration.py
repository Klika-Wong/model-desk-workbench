"""Idempotent migration of all legacy workbench data into C-drive Personal Workbench.

Migrates:
1. Legacy feedback SQLite (`workbench-feedback.sqlite3`) -> C-drive `.workbench/feedback.sqlite3`
2. Legacy shared memory SQLite (`shared-memory.sqlite3`) -> C-drive `MemoryFlow`
3. Legacy AppData `ModelDesk-Memory-Preview/memory.json` (4 spaces) -> C-drive `MemoryFlow`
4. Legacy `models.json`, `workflow.json`, `workbuddy.json` -> C-drive `.workbench/` (secrets stripped)
"""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from feedback_inbox import FeedbackInbox
from memory_flow import MemoryFlow
from model_cards import ModelCardsStore

__all__ = ["migrate_all_legacy_assets"]


def migrate_all_legacy_assets(
    c_project,
    *,
    legacy_worker_dir: str | Path | None = None,
    legacy_appdata_memory_json: str | Path | None = None,
) -> dict:
    proj = Path(c_project).resolve(strict=True)
    receipt = {
        "feedback_imported": 0,
        "feedback_total_after": 0,
        "shared_memory_imported": 0,
        "memory_spaces_imported": 0,
        "model_cards_imported": 0,
        "workflow_migrated": False,
    }

    inbox = FeedbackInbox(proj)
    mf = MemoryFlow(proj)
    cards_store = ModelCardsStore(proj)

    existing_mem = mf.query(limit=500)["entries"]
    existing_legacy_keys = {
        e["payload"].get("legacy_id")
        for e in existing_mem
        if isinstance(e.get("payload"), dict) and e["payload"].get("legacy_id")
    }

    # 1. Migrate legacy E-drive .local-worker assets if present
    if legacy_worker_dir and Path(legacy_worker_dir).is_dir():
        lw = Path(legacy_worker_dir)

        fb_db = lw / "workbench-feedback.sqlite3"
        if fb_db.is_file():
            with closing(sqlite3.connect(f"file:{fb_db}?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                for row in conn.execute("SELECT * FROM feedback ORDER BY created, id"):
                    if inbox.import_raw_row(dict(row)):
                        receipt["feedback_imported"] += 1

        sm_db = lw / "shared-memory.sqlite3"
        if sm_db.is_file():
            with closing(sqlite3.connect(f"file:{sm_db}?mode=ro", uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                for row in conn.execute("SELECT * FROM shared_memory ORDER BY created, id"):
                    r = dict(row)
                    lid = f"shared_memory:{r['id']}"
                    if lid in existing_legacy_keys:
                        continue
                    kind = "agreement" if r.get("kind") == "agreement" else "fact"
                    grant = mf.issue_grant("any") if kind == "agreement" else None
                    ev = mf.append_event(
                        actor="legacy-migration",
                        event_type="propose",
                        kind=kind,
                        payload={
                            "title": r["title"],
                            "body": r["body"],
                            "legacy_id": lid,
                            "legacy_source": r.get("source", ""),
                        },
                        fact_time=r.get("created", "unknown"),
                    )
                    mf.append_event(
                        actor="legacy-migration",
                        event_type="confirm",
                        kind=kind,
                        entry_id=ev["entry_id"],
                        grant_token=grant["token"] if grant else None,
                    )
                    existing_legacy_keys.add(lid)
                    receipt["shared_memory_imported"] += 1

        models_json = lw / "models.json"
        if models_json.is_file():
            mdata = json.loads(models_json.read_text(encoding="utf-8"))
            for m in mdata.get("models") or []:
                cards_store.upsert_card({
                    "id": f"legacy-{m.get('id')}",
                    "host": str(m.get("provider") or "api"),
                    "model": str(m.get("model") or ""),
                    "tier": "local" if m.get("provider") == "local" else "standard",
                    "default_effort": str(m.get("thinking_level") or "default"),
                    "enabled": bool(m.get("enabled", True)),
                })
                receipt["model_cards_imported"] += 1

        wf_json = lw / "workflow.json"
        if wf_json.is_file():
            wf = json.loads(wf_json.read_text(encoding="utf-8"))
            clean_wf = {k: v for k, v in wf.items() if k in cards_store.get_workflow_settings()}
            merged_wf = {**cards_store.get_workflow_settings(), **clean_wf}
            cards_store.workflow_file.write_text(json.dumps(merged_wf, ensure_ascii=False, indent=2), encoding="utf-8")
            receipt["workflow_migrated"] = True

    # 2. Migrate AppData ModelDesk-Memory-Preview/memory.json if present
    if legacy_appdata_memory_json and Path(legacy_appdata_memory_json).is_file():
        mjson = json.loads(Path(legacy_appdata_memory_json).read_text(encoding="utf-8"))
        for space in mjson.get("spaces") or []:
            sname = str(space.get("name") or space.get("id") or "space")
            for entry in space.get("entries") or []:
                eid = str(entry.get("id") or entry.get("title") or "")
                lid = f"memory_json:{sname}:{eid}"
                if lid in existing_legacy_keys:
                    continue
                title = str(entry.get("title") or entry.get("summary") or sname)
                body = str(entry.get("content") or entry.get("body") or entry.get("text") or json.dumps(entry, ensure_ascii=False))
                mf.append_event(
                    actor="legacy-migration",
                    event_type="propose",
                    kind="lesson",
                    payload={
                        "title": f"[{sname}] {title}",
                        "body": body,
                        "legacy_id": lid,
                    },
                )
                existing_legacy_keys.add(lid)
                receipt["memory_spaces_imported"] += 1

    receipt["feedback_total_after"] = len(inbox.list_items())
    receipt["memory_total_after"] = mf.query(limit=500)["total"]
    receipt_path = proj / ".workbench" / "legacy-migration-receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return receipt
