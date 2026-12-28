"""Offline tests. All project data, usage supplements and cursors are synthetic."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import task_dialogue as history
from v6_store import V6Store


class TaskHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = V6Store(self.root, hosts_override={})

    def seed(self, pairs, task="T", host="codex", status="completed"):
        with self.store.connect(write=True) as db:
            db.executemany("""INSERT INTO task_dialogue_turns
                (id,task,host,role,model,scope,native,status,question,answer,receipt,changed,usage)
                VALUES(?,?,?,'chat','fixture','local','native',?,'question',?,'{}','[]','{}')""",
                ((ident, task, host, status, answer) for ident, answer in pairs))

    def page(self, task="T", host="codex", **query):
        return history.dialogue_history(self.store, task, host, query)

    def test_legacy_shape_and_history_beyond_sixty(self):
        self.seed([(str(i), "x" * 17000) for i in range(79)])
        legacy = self.page()
        self.assertEqual(legacy, dict(turns=history.rows(self.store, "T", "codex")))
        self.assertEqual(len(legacy["turns"]), 60)
        self.assertNotIn("seq", legacy["turns"][0])
        self.assertEqual(len(legacy["turns"][0]["answer"]), 17000)
        result = self.page(limit="12")
        ids = []
        while True:
            self.assertLessEqual(len(result["turns"]), 12)
            ids[:0] = [r["id"] for r in result["turns"]]
            if not result["has_more"]:
                break
            result = self.page(before=str(result["turns"][0]["seq"]))
        self.assertEqual(ids, [str(i) for i in range(79)])

    def test_stable_keysets_across_insert_and_removed_anchor(self):
        self.assertEqual(self.page(limit="2"), dict(turns=[], has_more=False))
        self.seed([(str(i), "") for i in range(6)])
        result = self.page(limit="2")
        self.assertEqual([r["seq"] for r in result["turns"]], [5, 6])
        self.seed([("new", "live")])
        with self.store.connect(write=True) as db:
            db.execute("DELETE FROM task_dialogue_turns WHERE seq=5")
        older = self.page(before="5", limit="2")
        newer = self.page(after="5", limit="1")
        self.assertEqual([r["seq"] for r in older["turns"]], [3, 4])
        self.assertTrue(older["has_more"])
        self.assertEqual([r["seq"] for r in newer["turns"]], [6])
        self.assertTrue(newer["has_more"])
        self.assertFalse(self.page(after="6", limit="1")["has_more"])
        self.assertEqual(self.page(after="7"), dict(turns=[], has_more=False))

    def test_pending_poll_refreshes_one_without_loading_prior_answers(self):
        self.seed([(str(i), "old") for i in range(50)])
        self.seed([("current", "first")], status="pending")
        with self.store._task_snapshot() as db:
            plan = " ".join(row[3] for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT seq FROM task_dialogue_turns "
                "WHERE task=? AND host=? AND seq>=? ORDER BY seq ASC LIMIT ?", ("T","codex",51,13)))
        self.assertIn("dialogue_by_history", plan)
        self.assertNotIn("TEMP B-TREE", plan)
        with patch.object(history, "_answer_part", wraps=history._answer_part) as read:
            self.assertEqual(self.page(since="51")["turns"][0]["answer"], "first")
            self.assertEqual(read.call_count, 1)
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET answer='final',status='completed' WHERE seq=51")
        self.seed([("next", "next")])
        self.assertEqual([r["answer"] for r in self.page(since="51")["turns"]], ["final", "next"])

    def test_answer_boundaries_unicode_null_and_backward_reads(self):
        n = history.ANSWER_CHARS
        texts = ["", "a" * n, "x" * (n+1), "\x00" + "😀猫" * n + "end"]
        self.seed(list(enumerate(texts)))
        for turn, expected in zip(self.page(limit="4")["turns"], texts, strict=True):
            part, answer = turn, turn["answer"]
            self.assertEqual(part["answer_more"], len(expected) > n)
            self.assertLessEqual(len(answer), n)
            while part["answer_more"]:
                part = self.page(turn_id=turn["id"], answer_offset=str(part["answer_offset"]))
                self.assertLessEqual(len(part["answer"]), n)
                answer += part["answer"]
                self.assertEqual(part["answer_offset"], len(answer))
            self.assertEqual(answer, expected)
            self.assertEqual(self.page(turn_id=turn["id"], answer_offset="0")["answer"], expected[:n])

    def test_invalid_ranges_and_isolation(self):
        self.seed([("id", "private")])
        self.seed([("other", "different")], host="claude")
        self.seed([("task", "unrelated")], task="B")
        self.assertEqual([r["id"] for r in self.page(limit="30")["turns"]], ["id"])
        for query in ({"host": "bogus"}, {"limit": "0"}, {"limit": "31"}, {"limit": True},
                      {"before": "0"}, {"before": "00"}, {"since": "1.0"}, {"after": "9999999999999999"},
                      {"before": "1", "after": "2"}, {"turn_id": "id"}, {"answer_offset": "0"},
                      {"turn_id":"id", "answer_offset":"-1"}, {"turn_id":"id", "answer_offset":"7"},
                      {"turn_id":"id", "answer_offset":"0", "limit":"2"}):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.page(**query)
        for key in ("other", "task", "missing"):
            with self.assertRaises(KeyError):
                self.page(turn_id=key, answer_offset="0")
        other = self.root / "other"
        other.mkdir()
        self.store = V6Store(other, hosts_override={})
        with self.assertRaises(KeyError):
            self.page(turn_id="id", answer_offset="0")
        self.assertFalse(self.page(since="1")["turns"])

    def test_gemini_usage_and_steps_match_existing_receipts(self):
        self.seed([("g", "response")], host="gemini")
        with self.store.connect(write=True) as db:
            db.execute("UPDATE task_dialogue_turns SET actual_model='verified', steps=?, usage=?",
                       (json.dumps({"items":[{"status":"running"}]}), '{"input_tokens":42}'))
        with self.store.ledger.exchange.connect() as db:
            db.execute("INSERT INTO call_records(id,metadata,recorded_at) VALUES('dialog-g','{}',datetime('now'))")
            db.execute("INSERT INTO native_usage_supplements VALUES('dialog-g',?)", ('{"output_tokens":9}',))
        result = self.page(host="gemini", limit="1")["turns"][0]
        self.assertEqual(result["usage"], dict(input_tokens=42, output_tokens=9))
        self.assertEqual(result["model_source"], "native_session")
        self.assertEqual(result["steps"][0]["status"], "unknown")
        for key, value in history.rows(self.store, "T", "gemini")[0].items():
            self.assertEqual(result[key], value)
