"""C-drive self-contained Feedback Inbox (`.workbench/feedback.sqlite3`).

Replaces legacy E-drive `feedback.py` and preserves all migrated historical
feedback records, states, timestamps, and resolution notes.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3

__all__ = ["FeedbackError", "STATES", "FeedbackInbox"]

STATES = ("new", "triaged", "in_progress", "resolved", "closed")
_LIMITS = {"title": 120, "detail": 2500, "source": 80}


class FeedbackError(ValueError):
    """Raised when feedback fields or state transitions are invalid."""


def _is_link(path: Path | str) -> bool:
    raw = str(path)
    if os.path.islink(raw):
        return True
    is_junc = getattr(os.path, "isjunction", None)
    if is_junc is not None:
        try:
            if is_junc(raw):
                return True
        except OSError:
            return True
    return False


class FeedbackInbox:
    """Project-bound SQLite feedback inbox."""

    def __init__(self, project):
        cand = Path(project).absolute()
        for p in [cand, *cand.parents]:
            if _is_link(p):
                raise FeedbackError("linked project refused")
        self.project = cand.resolve(strict=True)
        wb = self.project / ".workbench"
        if wb.exists() and _is_link(wb):
            raise FeedbackError("linked .workbench refused")
        wb.mkdir(exist_ok=True)
        self.db_path = wb / "feedback.sqlite3"
        if self.db_path.exists() and _is_link(self.db_path):
            raise FeedbackError("linked feedback db refused")
        self._init_db()

    def _init_db(self) -> None:
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    source TEXT NOT NULL,
                    state TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created TEXT NOT NULL,
                    updated TEXT NOT NULL
                )"""
            )

    def list_items(self, state: str | None = None) -> list[dict]:
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            if state:
                rows = conn.execute(
                    "SELECT * FROM feedback WHERE state=? ORDER BY updated DESC, id", (state,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM feedback ORDER BY updated DESC, id").fetchall()
        return [dict(r) for r in rows]

    def submit(self, title: str, detail: str, source: str = "desktop") -> dict:
        clean = {}
        for k, val in (("title", title), ("detail", detail), ("source", source)):
            if not isinstance(val, str) or not val.strip() or len(val.strip()) > _LIMITS[k] or "\x00" in val:
                raise FeedbackError(f"invalid {k}")
            clean[k] = val.strip()
        fid = "FB-" + hashlib.sha256(
            json.dumps(clean, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:20]
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO feedback VALUES (?, ?, ?, ?, 'new', '', ?, ?)",
                (fid, clean["title"], clean["detail"], clean["source"], now, now),
            )
            st = conn.execute("SELECT state FROM feedback WHERE id=?", (fid,)).fetchone()[0]
        return {"id": fid, "state": st, "duplicate": cur.rowcount == 0}

    def update_state(self, feedback_id: str, state: str, note: str = "") -> dict:
        if state not in STATES:
            raise FeedbackError("invalid feedback state")
        clean_note = (note or "").strip()
        if len(clean_note) > 600:
            raise FeedbackError("note exceeds 600 chars")
        if state in ("resolved", "closed") and not clean_note:
            raise FeedbackError("resolved/closed state requires verification note")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            cur = conn.execute(
                "UPDATE feedback SET state=?, note=?, updated=? WHERE id=?",
                (state, clean_note, now, feedback_id.strip()),
            )
            if cur.rowcount != 1:
                raise FeedbackError("feedback id not found")
        return {"id": feedback_id.strip(), "state": state, "note": clean_note}

    def import_raw_row(self, row: dict) -> bool:
        """Idempotently import a historical row preserving original ID and timestamps."""
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn, conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO feedback VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(row["id"]),
                    str(row["title"]),
                    str(row["detail"]),
                    str(row.get("source") or "legacy"),
                    str(row.get("state") or "new"),
                    str(row.get("note") or ""),
                    str(row.get("created") or ""),
                    str(row.get("updated") or ""),
                ),
            )
        return cur.rowcount == 1
