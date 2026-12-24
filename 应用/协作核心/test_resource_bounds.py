"""Bounded memory reads and startup recovery, using synthetic projects only."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v6_store import V6Store
from v6_runner import RunManager


class ResourceBounds(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = V6Store(Path(folder.name), hosts_override={})
        self.memory = self.store.memory

    def seed(self):
        for i in range(9):
            self.memory.append_event("codex", "propose" if i < 7 else "capture", "fact",
                                     {"title": f"Straße {i}", "text": "common 中台 a%b_c"})
        self.memory.rebuild_index()

    def test_total_and_stage_before_limit(self):
        self.seed()
        with patch.object(self.memory, "_row_to_entry", wraps=self.memory._row_to_entry) as decode:
            for search in ("", "common", "中台", "ommo", "%b_"):
                with self.subTest(search=search):
                    decode.reset_mock()
                    page = self.memory.query(stage="candidate", q=search, limit=2)
                    self.assertEqual(page["total"], 7)
                    self.assertEqual([e["title"] for e in page["items"]], ["Straße 6", "Straße 5"])
                    self.assertIs(page["items"], page["entries"])
                    self.assertEqual(decode.call_count, 2)
            self.assertEqual(self.memory.query(q="a%bZc")["total"], 0)
            self.assertEqual(self.memory.query(q="%_")["total"], 0)

    def test_desktop_filter_keeps_unicode_stage_and_full_counts(self):
        self.seed()
        with patch.object(self.memory, "_row_to_entry", wraps=self.memory._row_to_entry) as decode:
            result = self.store.memory_query(stage="captured", q="中台 STRASSE 7")
            self.assertEqual([e["title"] for e in result["entries"]], ["Straße 7"])
            self.assertEqual(result["counts"]["total"], 9)
            self.assertEqual(decode.call_count, 1)
        self.assertEqual(len(self.store.memory_query(stage="all", q=" ")["entries"]), 9)

    def test_startup_skips_history_and_preserves_pending_precedence(self):
        with self.store.connect(write=True) as db:
            for rid, state in (("done", "accepted"), ("run", "running"), ("check", "reviewing"),
                               ("intent", "running"), ("settle", "submitted")):
                self.store._save_run(db, dict(run_id=rid, state=state,
                    pending_acceptance={"stage_id": "s"} if rid in ("intent", "settle") else None,
                    stages=[dict(stage_id="s", state=state, seq=0, output="x"*8192)]))
        self.assertEqual(self.store.recovery_candidates(), [
            ("settle", True), ("intent", True), ("check", False), ("run", False)])
        with patch.object(self.store, "_load_run", side_effect=AssertionError("read history")), \
                patch.object(RunManager, "_settle_acceptance") as settle, \
                patch.object(RunManager, "_recover_if_unowned") as recover:
            manager = RunManager(self.store)
            self.addCleanup(manager.shutdown)
            self.assertEqual([c.args[0] for c in settle.call_args_list], ["settle", "intent"])
            self.assertEqual([c.args[0] for c in recover.call_args_list], ["check", "run"])

    def test_startup_still_checks_record_identity(self):
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO v6_runs VALUES (?,?,?)", ("ok", "accepted", '{"run_id":"wrong"}'))
        with self.assertRaisesRegex(ValueError, "标识"):
            self.store.recovery_candidates()
