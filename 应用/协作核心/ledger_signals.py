"""Record only numeric shared checkpoint revisions and hashed file signals. Never archive prompt text."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

import mcp_center as center

REF_PATTERN = re.compile(r"\b(hl-[0-9a-f]{12})\b")


def task_topic(task, *, stage=False):
    key = ("stage/" if stage else "task/") + str(task)
    return "wb-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def turn_ref(turn_id):
    return "hl-" + hashlib.sha256(str(turn_id).encode("utf-8")).hexdigest()[:12]


def valid_ref(value):
    return isinstance(value, str) and bool(re.fullmatch(r"hl-[0-9a-f]{12}", value))


def extract_refs(args, bound_ref=None):
    refs = set()
    if valid_ref(bound_ref):
        refs.add(bound_ref)
    if isinstance(args, dict):
        summary = args.get("summary")
        if isinstance(summary, str):
            refs.update(REF_PATTERN.findall(summary))
        progress = args.get("progress")
        if isinstance(progress, dict):
            for val in progress.values():
                if isinstance(val, str):
                    refs.update(REF_PATTERN.findall(val))
    return refs


def _topic_fp(topic):
    return hashlib.sha256(topic.encode("utf-8")).hexdigest()


def _norm_rel(relative, root=None):
    if not isinstance(relative, str) or not relative.strip():
        return ""
    text = relative.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if root is not None:
        try:
            base = Path(root).resolve()
            resolved = (base / text).resolve()
            if not resolved.is_relative_to(base):
                return ""
            text = resolved.relative_to(base).as_posix()
        except (OSError, RuntimeError, ValueError):
            return ""
    else:
        parts = [p for p in text.split("/") if p and p != "."]
        if not parts or ".." in parts or ":" in parts[0]:
            return ""
        text = "/".join(parts)
    return text.casefold()


def _path_id(norm_rel):
    return hashlib.sha256(norm_rel.encode("utf-8")).hexdigest()[:16]


def declared_snapshot(root, files):
    """Hash declared task files inside root into {opaque_path_id: content_sha256_or_missing}."""
    try:
        base = Path(root).resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return {}
    snap = {}
    for relative in list(files or ())[:30]:
        norm = _norm_rel(relative, base)
        if not norm:
            continue
        pid = _path_id(norm)
        if pid in snap:
            continue
        try:
            path = (base / relative).resolve()
            if not path.is_relative_to(base):
                continue
            if path.is_file() and not path.is_symlink():
                with path.open("rb") as fh:
                    snap[pid] = hashlib.file_digest(fh, "sha256").hexdigest()
            elif not path.exists():
                snap[pid] = "missing"
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
    return snap


def _ensure_tables(db):
    # The previous desktop may still be using the unversioned tables.
    # Preserve them and copy any outstanding reminders once into the new schema.
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    migrate = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_writes_v2'").fetchone()
    db.execute("CREATE TABLE IF NOT EXISTS saved(topic TEXT PRIMARY KEY, rev INTEGER NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS topic_signals(
        topic TEXT PRIMARY KEY, skipped_sensitive INTEGER NOT NULL, rev INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS write_events(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL, host TEXT NOT NULL, role TEXT NOT NULL, author TEXT NOT NULL,
        rev INTEGER NOT NULL, covered TEXT NOT NULL, hashes TEXT NOT NULL, refs TEXT NOT NULL, at INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS turn_baselines_v2(
        turn_id TEXT PRIMARY KEY, topic TEXT NOT NULL, ref TEXT NOT NULL, host TEXT NOT NULL, role TEXT NOT NULL,
        start_seq INTEGER NOT NULL, start_rev INTEGER NOT NULL, snapshot TEXT NOT NULL, at INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS pending_writes_v2(
        topic TEXT NOT NULL, ref TEXT NOT NULL, host TEXT NOT NULL, role TEXT NOT NULL, author TEXT NOT NULL,
        since_rev INTEGER NOT NULL, since_seq INTEGER NOT NULL, dirty TEXT NOT NULL, updated_at INTEGER NOT NULL,
        PRIMARY KEY(topic, ref))""")

    if migrate:
        columns = {row[1] for row in db.execute("PRAGMA table_info(pending_writes)")}
        if {"topic","host","role","since_rev","dirty","updated_at"} <= columns:
            for topic, host, role, rev, dirty, stamp in db.execute(
                    "SELECT topic,host,role,since_rev,dirty,updated_at FROM pending_writes"):
                ref = turn_ref(json.dumps([topic,host,role,stamp]))
                db.execute("INSERT INTO pending_writes_v2 VALUES(?,?,?,?,?,?,?,?,?)",
                           (topic,ref,host,role,"",rev,0,dirty,stamp))


def revision_hint(key, topic, revision=None):
    # Task ids and project titles should not appear in the local call log.
    try:
        fingerprint = _topic_fp(topic)
        path = center.config_path(key).with_suffix(".ledger.sqlite3")
        if revision is None and not path.is_file():
            return 0
        if revision is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
            if revision is not None:
                db.execute("CREATE TABLE IF NOT EXISTS saved(topic TEXT PRIMARY KEY, rev INTEGER NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS topic_signals(
                    topic TEXT PRIMARY KEY, skipped_sensitive INTEGER NOT NULL, rev INTEGER NOT NULL)""")
                db.execute("INSERT INTO saved VALUES(?,?) ON CONFLICT(topic) DO UPDATE "
                           "SET rev=max(rev, excluded.rev)", (fingerprint, revision))
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='saved'").fetchone():
                return 0
            row = db.execute("SELECT rev FROM saved WHERE topic=?", (fingerprint,)).fetchone()
            return int(row[0]) if row else 0
    except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
        return 0


def begin_turn(key, topic, host, turn_id, before_snapshot, *, role="", ref=None):
    if (not isinstance(topic, str) or not topic or not isinstance(host, str) or not host
            or not isinstance(turn_id, str) or not turn_id or not isinstance(before_snapshot, dict)
            or not before_snapshot):
        return
    role = role or ""
    corr = ref if valid_ref(ref) else turn_ref(turn_id)
    try:
        fp = _topic_fp(topic)
        path = center.config_path(key).with_suffix(".ledger.sqlite3")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
            _ensure_tables(db)
            rev_row = db.execute("SELECT rev FROM saved WHERE topic=?", (fp,)).fetchone()
            seq_row = db.execute("SELECT coalesce(max(seq), 0) FROM write_events").fetchone()
            start_rev = int(rev_row[0]) if rev_row else 0
            start_seq = int(seq_row[0]) if seq_row else 0
            db.execute(
                "INSERT OR REPLACE INTO turn_baselines_v2 VALUES(?,?,?,?,?,?,?,?,?)",
                (turn_id, fp, corr, host, role, start_seq, start_rev,
                 json.dumps(before_snapshot, separators=(",", ":"), sort_keys=True), int(time.time())),
            )
            db.execute("""DELETE FROM turn_baselines_v2 WHERE rowid NOT IN (
                SELECT rowid FROM turn_baselines_v2 ORDER BY at DESC, rowid DESC LIMIT 200)""")
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return


def cancel_turn(key, turn_id):
    if not isinstance(turn_id, str) or not turn_id:
        return
    try:
        path = center.config_path(key).with_suffix(".ledger.sqlite3")
        if not path.is_file():
            return
        with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='turn_baselines_v2'").fetchone():
                db.execute("DELETE FROM turn_baselines_v2 WHERE turn_id=?", (turn_id,))
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return


def finish_turn(key, turn_id, after_snapshot):
    if not isinstance(turn_id, str) or not turn_id or not isinstance(after_snapshot, dict):
        return
    try:
        path = center.config_path(key).with_suffix(".ledger.sqlite3")
        if not path.is_file():
            return
        with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
            _ensure_tables(db)
            row = db.execute(
                "SELECT topic, ref, host, role, start_seq, start_rev, snapshot FROM turn_baselines_v2 WHERE turn_id=?",
                (turn_id,),
            ).fetchone()
            if not row:
                return
            db.execute("DELETE FROM turn_baselines_v2 WHERE turn_id=?", (turn_id,))
            fp, ref, host, role, start_seq, start_rev, raw_before = row
            before = json.loads(raw_before)
            changed = sorted(pid for pid in (set(before) | set(after_snapshot))
                             if before.get(pid) != after_snapshot.get(pid))
            if not changed:
                return
            rev_row = db.execute("SELECT rev FROM saved WHERE topic=?", (fp,)).fetchone()
            cur_max_rev = int(rev_row[0]) if rev_row else 0
            seq_row = db.execute("SELECT coalesce(max(seq), 0) FROM write_events").fetchone()
            cur_max_seq = int(seq_row[0]) if seq_row else 0

            events = db.execute(
                "SELECT seq, author, rev, covered, hashes, refs FROM write_events "
                "WHERE topic=? AND host=? AND role=? AND seq>? AND rev>? ORDER BY seq ASC",
                (fp, host, role, int(start_seq), int(start_rev)),
            ).fetchall()

            matched = None
            for ev in events:
                ev_refs = set(json.loads(ev[5]))
                if role:
                    if ev[1] == f"{host}:{role}" and (not ev_refs or ref in ev_refs):
                        matched = ev
                else:
                    if ref in ev_refs:
                        matched = ev

            uncovered = changed
            since_rev = cur_max_rev
            since_seq = cur_max_seq
            ev_author = ""
            if matched is not None:
                ev_seq, ev_author, ev_rev, covered_raw, hashes_raw, _ = matched
                covered_set = set(json.loads(covered_raw))
                written_hashes = json.loads(hashes_raw) if hashes_raw else {}
                uncovered = [
                    pid for pid in changed
                    if pid not in covered_set
                    or (pid in written_hashes and after_snapshot.get(pid) != written_hashes[pid])
                ]
                since_rev = max(cur_max_rev, int(ev_rev))
                since_seq = int(ev_seq)
            if not uncovered:
                return
            db.execute(
                "INSERT OR REPLACE INTO pending_writes_v2 VALUES(?,?,?,?,?,?,?,?,?)",
                (fp, ref, host, role, ev_author, since_rev, since_seq,
                 json.dumps(uncovered, separators=(",", ":")), int(time.time())),
            )
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return


def pending_handoff(key, topic, host=None, *, role=""):
    if not isinstance(topic, str) or not topic:
        return [] if host is None else None
    role = role or ""
    try:
        path = center.config_path(key).with_suffix(".ledger.sqlite3")
        if not path.is_file():
            return [] if host is None else None
        fp = _topic_fp(topic)
        with closing(sqlite3.connect(path, timeout=0.5)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_writes_v2'").fetchone():
                return [] if host is None else None
            cols = {r[1] for r in db.execute("PRAGMA table_info(pending_writes_v2)").fetchall()}
            if "ref" not in cols:
                return [] if host is None else None
            # Partial receipts update an older row. Keep turn insertion order
            # so they cannot promote that turn over a newer pending handoff.
            if host is None:
                rows = db.execute(
                    "SELECT host, role, ref, since_rev, dirty FROM pending_writes_v2 "
                    "WHERE topic=? ORDER BY host, role, rowid ASC",
                    (fp,),
                ).fetchall()
                grouped = {}
                for h, r, ref, srev, raw_dirty in rows:
                    dirty = json.loads(raw_dirty)
                    if not dirty:
                        continue
                    slot = grouped.setdefault((h, r), dict(refs=[], dirty=set(), since_rev=0))
                    slot["refs"].append(ref)
                    slot["dirty"].update(dirty)
                    slot["since_rev"] = max(slot["since_rev"], int(srev))
                items = []
                for (h, r), slot in grouped.items():
                    item = dict(pending=True, topic=topic, host=h, ref=slot["refs"][-1],
                                refs=slot["refs"], changed_count=len(slot["dirty"]),
                                since_revision=slot["since_rev"])
                    if r:
                        item["role"] = r
                    items.append(item)
                return items

            rows = db.execute(
                "SELECT ref, since_rev, dirty FROM pending_writes_v2 "
                "WHERE topic=? AND host=? AND role=? ORDER BY rowid ASC",
                (fp, host, role),
            ).fetchall()
            refs = []
            dirty_union = set()
            since_rev = 0
            for ref, srev, raw_dirty in rows:
                dirty = json.loads(raw_dirty)
                if dirty:
                    refs.append(ref)
                    dirty_union.update(dirty)
                    since_rev = max(since_rev, int(srev))
            if not dirty_union:
                return None
            item = dict(pending=True, topic=topic, host=host, ref=refs[-1], refs=refs,
                        changed_count=len(dirty_union), since_revision=since_rev)
            if role:
                item["role"] = role
            return item
    except (sqlite3.Error, OSError, TypeError, ValueError):
        return [] if host is None else None


def _entry_project_root(key, server):
    try:
        entry = (center.load(key) or {}).get(server) or {}
        args = entry.get("args") or []
        if len(args) >= 7 and args[5] == "--project":
            return Path(args[6]).resolve()
    except (OSError, TypeError, ValueError, AttributeError):
        pass
    return None


def _verified_author(author, host, role):
    """Strict attribution check for clearing or satisfying obligations (never accepts None or coarse host)."""
    if not isinstance(author, str) or not author:
        return False
    if role:
        return author == f"{host}:{role}"
    return bool(re.fullmatch(rf"{re.escape(host)}:(?:worker|shared)-[0-9a-f]{{16,64}}", author))


def note_write(key, host, server, tool, args, result, *, role="", turn_ref=None):
    if (server != "ledger_" + host or tool != "task_handoff"
            or result.isError or not isinstance(args, dict) or not args.get("summary")):
        return
    payload = getattr(result, "structuredContent", None)
    if payload is None:
        # SDK 1.x can encode dict returns as one JSON text content item.
        items = getattr(result, "content", ())
        if len(items) != 1 or getattr(items[0], "type", None) != "text":
            return
        try:
            payload = json.loads(items[0].text)
        except (TypeError, ValueError, AttributeError):
            return
    if not isinstance(payload, dict) or payload.get("task_id") != args.get("task_id"):
        return
    revision = payload.get("revision")
    topic = args.get("task_id")
    expected = args.get("revision", 0)
    if not (isinstance(topic, str) and topic and type(revision) is int
            and type(expected) is int and revision == expected + 1 and revision > 0):
        return
    role = role or ""
    author = payload.get("author")
    # Reject explicitly mismatched host/role author even for numeric hint updates.
    if author is not None:
        if not isinstance(author, str) or not (author == host or author.startswith(host + ":")):
            return
        if role and author != f"{host}:{role}":
            return
    receipt = payload.get("receipt")
    if receipt is not None and (not isinstance(receipt, dict) or not receipt.get("ok")):
        return
    skipped_raw = receipt.get("skipped_sensitive") if isinstance(receipt, dict) else None
    skipped_count = len(skipped_raw) if isinstance(skipped_raw, list) else 0

    # Full verified evidence required to satisfy a turn or clear any pending obligation.
    verified_receipt = (
        _verified_author(author, host, role)
        and isinstance(receipt, dict)
        and receipt.get("ok") is True
        and receipt.get("verified") is True
        and not receipt.get("changed")
        and not receipt.get("missing")
        and isinstance(receipt.get("unchanged"), list)
        and len(receipt["unchanged"]) > 0
    )
    root = _entry_project_root(key, server) if verified_receipt else None
    covered_pids = set()
    written_hashes = {}
    if verified_receipt:
        unchanged = receipt["unchanged"]
        covered_pids = {_path_id(n) for p in unchanged if (n := _norm_rel(p, root))}
        if not covered_pids:
            verified_receipt = False
        elif root is not None:
            written_hashes = declared_snapshot(root, unchanged)
    refs_set = extract_refs(args, bound_ref=turn_ref)

    try:
        fp = _topic_fp(topic)
        path = center.config_path(key).with_suffix(".ledger.sqlite3")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
            _ensure_tables(db)
            prev_row = db.execute("SELECT rev FROM saved WHERE topic=?", (fp,)).fetchone()
            prev_max_rev = int(prev_row[0]) if prev_row else 0
            db.execute("INSERT INTO saved VALUES(?,?) ON CONFLICT(topic) DO UPDATE "
                       "SET rev=max(rev, excluded.rev)", (fp, revision))
            if isinstance(receipt, dict):
                db.execute(
                    "INSERT INTO topic_signals VALUES(?,?,?) ON CONFLICT(topic) DO UPDATE SET "
                    "skipped_sensitive=CASE WHEN excluded.rev>=topic_signals.rev THEN excluded.skipped_sensitive "
                    "ELSE topic_signals.skipped_sensitive END, rev=max(topic_signals.rev, excluded.rev)",
                    (fp, skipped_count, revision),
                )
            # Only fresh, verified, attributable receipts with explicit file coverage may clear obligations.
            if not verified_receipt or revision <= prev_max_rev:
                return
            cur = db.execute(
                "INSERT INTO write_events(topic, host, role, author, rev, covered, hashes, refs, at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (fp, host, role, author, revision,
                 json.dumps(sorted(covered_pids), separators=(",", ":")),
                 json.dumps(written_hashes, separators=(",", ":"), sort_keys=True),
                 json.dumps(sorted(refs_set), separators=(",", ":")),
                 int(time.time())),
            )
            next_seq = int(cur.lastrowid)
            db.execute("""DELETE FROM write_events WHERE seq NOT IN (
                SELECT seq FROM write_events ORDER BY seq DESC LIMIT 200)""")

            rows = db.execute(
                "SELECT ref, author, since_rev, since_seq, dirty FROM pending_writes_v2 "
                "WHERE topic=? AND host=? AND role=?",
                (fp, host, role),
            ).fetchall()
            for p_ref, p_author, p_srev, p_sseq, raw_dirty in rows:
                if revision <= int(p_srev) or next_seq <= int(p_sseq):
                    continue
                if role:
                    if refs_set and p_ref not in refs_set:
                        continue
                else:
                    # Temporary worker/shared identities cannot clear pending items by host alone.
                    if p_ref not in refs_set:
                        continue
                remaining = [pid for pid in json.loads(raw_dirty) if pid not in covered_pids]
                if not remaining:
                    db.execute("DELETE FROM pending_writes_v2 WHERE topic=? AND ref=?", (fp, p_ref))
                else:
                    db.execute(
                        "UPDATE pending_writes_v2 SET dirty=?, updated_at=? WHERE topic=? AND ref=?",
                        (json.dumps(remaining, separators=(",", ":")), int(time.time()), fp, p_ref),
                    )
    except (sqlite3.Error, OSError, TypeError, ValueError, OverflowError):
        return


def sensitive_signal(key, topic, root=None, files=None):
    """Count sensitive declared inputs or receipt-reported skipped_sensitive paths without storing names."""
    declared_bad = 0
    if files:
        import evidence
        base = None
        if root is not None:
            try:
                base = Path(root).resolve()
            except (OSError, RuntimeError, TypeError, ValueError):
                base = None
        for relative in list(files or ())[:30]:
            try:
                norm = evidence._normalize_relative(relative)
                evidence._check_sensitive(norm)
                if base is not None:
                    candidate = base / norm
                    if candidate.is_symlink() or (hasattr(candidate, "is_junction") and candidate.is_junction()):
                        declared_bad += 1
                    else:
                        resolved = candidate.resolve()
                        if not resolved.is_relative_to(base):
                            declared_bad += 1
            except Exception:
                declared_bad += 1
    receipt_bad = 0
    if isinstance(topic, str) and topic:
        try:
            path = center.config_path(key).with_suffix(".ledger.sqlite3")
            if path.is_file():
                fp = _topic_fp(topic)
                with closing(sqlite3.connect(path, timeout=0.5)) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='topic_signals'").fetchone():
                        row = db.execute("SELECT skipped_sensitive FROM topic_signals WHERE topic=?", (fp,)).fetchone()
                        if row:
                            receipt_bad = max(0, int(row[0]))
        except (sqlite3.Error, OSError, TypeError, ValueError):
            receipt_bad = 0
    return max(declared_bad, receipt_bad)


def file_signal(root, files):
    # Invalidate the cached prompt on changes to declared task inputs only.
    digest = hashlib.sha256()
    for relative in list(files or ())[:30]:
        try:
            path = (root / relative).resolve()
            if path.is_relative_to(root):
                if path.exists():
                    stat = path.stat()
                    digest.update(repr((relative, stat.st_size, stat.st_mtime_ns, stat.st_ino)).encode())
                else:
                    digest.update(repr((relative, "missing")).encode())
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
    return digest.hexdigest()[:12]
