import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from benefits.ledger import task_receipts
from call_ledger import CallLedger
from handoff_usage import read_export


def usage():
    # hl 0.5.0 publishes cumulative counters for tasks and peers, not turn IDs.
    def row(count, reported, estimated, partial):
        return dict(dispatches=count,
                    provider_reported=dict(input_tokens=reported, output_tokens=1 if reported else None,
                                           total_tokens=reported + 1 if reported else None, partial=partial),
                    local_estimates=dict(input_tokens=estimated, output_tokens=count,
                                         total_tokens=estimated + count, partial=False))
    return dict(scope=dict(approval="run", topic=None), task_totals=row(2, 6, 10, True),
                peers=dict(a=row(1, 6, 7, False), b=row(1, None, 3, True)))


def team(status):
    return dict(run="run", manual=True, board=dict(goal="private"),
                turns=[dict(actor="a", revision=1, chars=15, phase="review", status=status, answer="private")])


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.ledger = CallLedger(self.root)
        for method in ("socket.socket.connect", "subprocess.Popen"):
            guard = patch(method, side_effect=AssertionError("offline only"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_usage_idempotent_read_only_producer(self):
        producer = self.root / ".handoff-ledger"
        producer.mkdir()
        marker = producer / "keep.json"
        marker.write_bytes(b"{}")
        data = self.root / "usage.json"
        data.write_text(json.dumps(usage()))
        for expected in (3, 0):
            result = self.ledger.import_handoff(read_export(data), revision=1)
            self.assertEqual(result["added"], expected)
        self.assertEqual(self.ledger.page()["total"], 0)
        report = task_receipts(self.ledger, "task", "run")
        self.assertIsNone(report["costs"]["categories"]["billed"]["known"])
        totals = report["handoff"]["task_totals"]
        self.assertEqual(totals["dispatches"], 2)
        self.assertEqual(totals["provider_reported"]["total_tokens"], 7)
        self.assertTrue(totals["provider_reported"]["partial"])
        a, b = (report["handoff"]["peers"][name] for name in "ab")
        self.assertEqual((a["quality"], b["quality"]), ("provider", "estimated"))
        self.assertIsNone(b["provider_reported"]["input_tokens"])
        self.assertIsNone(a["billed"])
        self.assertEqual(list(producer.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"{}")
        with self.assertRaises(ValueError):
            read_export(marker)

    def test_renamed_peer_cannot_inflate_the_same_snapshot(self):
        data = usage()
        self.ledger.import_handoff(data, revision=1)
        data["peers"]["c"] = data["peers"].pop("b")
        with self.assertRaisesRegex(ValueError, "peer set"):
            self.ledger.import_handoff(data, revision=1)
        with patch.object(self.ledger, "export", side_effect=AssertionError("no global export")):
            summary = task_receipts(self.ledger, "task", "run")
        self.assertEqual(set(summary["handoff"]["peers"]), {"a", "b"})

    def test_latest_snapshot_only_and_conflict(self):
        data = usage()
        self.ledger.import_handoff(data, revision=3)
        data["task_totals"]["budget_reserved_tokens"] = 25
        with self.assertRaises(ValueError):
            self.ledger.import_handoff(data, revision=3)
        self.ledger.import_handoff(data, revision=4)
        self.ledger.import_handoff(usage(), revision=3)
        saved = self.ledger.handoff_receipts("run")
        self.assertEqual(saved["revision"], 4)
        self.assertEqual(saved["task_totals"]["dispatches"], 2)
        self.assertEqual(saved["task_totals"]["budget_reserved_tokens"], 25)

    def test_team_refresh_and_rollback(self):
        self.ledger.import_handoff(team("running"))
        self.assertEqual(self.ledger.import_handoff(team("done"))["updated"], 1)
        self.assertEqual(self.ledger.import_handoff(team("done"))["updated"], 0)
        old = team("running")
        old["turns"].insert(0, dict(old["turns"][0], actor="b"))
        with self.assertRaises(ValueError):
            self.ledger.import_handoff(old)
        self.ledger.import_handoff(usage(), revision=1)
        saved = self.ledger.handoff_receipts("run")
        self.assertEqual(len(saved["turns"]), 1)
        self.assertEqual(saved["turns"][0]["status"], "done")
        self.assertNotIn("private", json.dumps(saved))
        self.assertEqual(saved["task_totals"]["dispatches"], 2)

    def test_scope_validation_and_newer_team_revision(self):
        data = usage()
        with self.assertRaises(ValueError):
            self.ledger.import_handoff(data)
        for bad in [dict(approval=None), dict(approval="run", topic="part")]:
            with self.assertRaises(ValueError):
                self.ledger.import_handoff(dict(data, scope=bad), revision=1)
        data.update(scope=dict(run="run", approval=None), team=dict(run="run", revision=9))
        data["task_totals"]["dispatches"] = True
        with self.assertRaises(ValueError):
            self.ledger.import_handoff(data)
        data["task_totals"]["dispatches"] = 2
        self.ledger.import_handoff(data)
        self.assertEqual(self.ledger.handoff_receipts("run")["revision"], 9)

    def test_partial_and_unknown_are_separate(self):
        data = usage()
        for rev, value, quality in [(1, 3, "partial_estimate"), (2, None, "unknown")]:
            data["peers"]["b"]["local_estimates"] = dict(input_tokens=value, partial=True)
            data["task_totals"]["local_estimates"] = dict(input_tokens=7 + (value or 0), output_tokens=1, partial=True)
            self.ledger.import_handoff(data, revision=rev)
            self.assertEqual(self.ledger.handoff_receipts("run")["peers"]["b"]["quality"], quality)
