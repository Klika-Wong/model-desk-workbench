"""Independent tests for interrupt recovery, handoff snapshot, and Workbench UI server."""
from __future__ import annotations

import json
import hashlib
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

CORE_DIR = Path(__file__).resolve().parent
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from project_connector import ConnectorError, Exchange  # noqa: E402
from workbench_ui import create_ui_server  # noqa: E402


class RecoveryAndHandoffTests(unittest.TestCase):
    def _make_project(self, root: Path) -> Path:
        proj = root / "proj"
        proj.mkdir()
        (proj / "note.md").write_text("initial\n", encoding="utf-8")
        ui_dir = proj / "工作台新界面"
        ui_dir.mkdir()
        (ui_dir / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
        return proj

    def test_recover_requeue_and_cancel_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._make_project(Path(tmp))
            ex = Exchange(proj)
            task = ex.enqueue("t1", "goal", ["note.md"], ["cond"])
            claimed = ex.claim(task["id"], "worker-a")
            self.assertEqual(claimed["state"], "running")

            # Requeue running task
            requeued = ex.recover(task["id"], "worker-a disconnected", action="requeue")
            self.assertEqual(requeued["state"], "queued")
            self.assertIsNone(requeued["worker"])
            self.assertIsNone(requeued["claim"])
            self.assertEqual(len(requeued["body"]["recovery_history"]), 1)

            # Re-claim by worker-b, submit, block, then cancel
            claimed_b = ex.claim(task["id"], "worker-b")
            ex.submit(task["id"], claimed_b["claim"], "partial")
            ex.review(task["id"], "blocked", "incomplete")

            cancelled = ex.recover(task["id"], "abandoned", action="cancel")
            self.assertEqual(cancelled["state"], "cancelled")
            self.assertEqual(cancelled["review"]["verdict"], "cancelled")

            # Cancelled task cannot be recovered or claimed again
            with self.assertRaises(ConnectorError):
                ex.recover(task["id"], "retry", action="requeue")
            with self.assertRaises(ConnectorError):
                ex.claim(task["id"], "worker-c")

    def test_recover_refuses_accepted_and_stale_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._make_project(Path(tmp))
            ex = Exchange(proj)
            t1 = ex.enqueue("t1", "goal", ["note.md"], ["cond"])
            c1 = ex.claim(t1["id"], "w1")
            ex.submit(t1["id"], c1["claim"], "done")
            ex.review(t1["id"], "accepted", "ok")
            with self.assertRaises(ConnectorError):
                ex.recover(t1["id"], "cannot undo accepted", action="requeue")

            t2 = ex.enqueue("t2", "goal", ["note.md"], ["cond"])
            ex.claim(t2["id"], "w2")
            (proj / "note.md").write_text("modified externally\n", encoding="utf-8")
            with self.assertRaises(ConnectorError):
                ex.recover(t2["id"], "stale", action="requeue")

    def test_old_claim_cannot_submit_or_recover_new_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            ex = Exchange(self._make_project(Path(tmp)))
            task = ex.enqueue("task", "goal", ["note.md"], ["condition"])
            first = ex.claim(task["id"], "first")["claim"]
            ex.recover(task["id"], "first executor stopped", expected_claim=first)
            second = ex.claim(task["id"], "second")["claim"]
            self.assertNotEqual(first, second)
            with self.assertRaises(ConnectorError):
                ex.submit(task["id"], first, "obsolete")
            with self.assertRaises(ConnectorError):
                ex.recover(task["id"], "stale browser", expected_claim=first)
            self.assertEqual(ex.get(task["id"])["claim"], second)

    def test_recovery_preserves_prior_result_and_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            ex = Exchange(self._make_project(Path(tmp)))
            task = ex.enqueue("task", "goal", ["note.md"], ["condition"])
            claim = ex.claim(task["id"], "first")["claim"]
            submitted = ex.submit(task["id"], claim, "partial output")
            ex.review(task["id"], "blocked", "independent failure")
            recovered = ex.recover(task["id"], "correct scoped attempt", expected_claim=claim)
            history = recovered["body"]["recovery_history"][-1]
            self.assertEqual(history["previous_result"], submitted["result"])
            self.assertEqual(history["previous_review"]["independent_evidence"], "independent failure")

    def test_handoff_detects_changes_and_covers_older_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._make_project(Path(tmp))
            ex = Exchange(proj)
            first = ex.enqueue("old active task", "goal", ["note.md"], ["condition"])
            for index in range(51):
                ex.enqueue(str(index), "goal", ["note.md"], ["condition"])
            snapshot = ex.handoff_snapshot()
            self.assertEqual(snapshot["counts"]["queued"], 52)
            self.assertIn(first["id"], {t["id"] for t in snapshot["tasks"]})
            digest = snapshot.pop("sha256")
            self.assertEqual(digest, hashlib.sha256(json.dumps(snapshot, ensure_ascii=False,
                sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest())
            (proj / "note.md").write_text("changed", encoding="utf-8")
            self.assertTrue(all(not t["evidence_check"]["ok"] for t in ex.handoff_snapshot()["tasks"]))

    def test_handoff_snapshot_and_ui_server_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = self._make_project(Path(tmp))
            ex = Exchange(proj)
            t1 = ex.enqueue("t1", "goal", ["note.md"], ["cond"])
            ex.claim(t1["id"], "w1")

            with self.assertRaises(ValueError):
                create_ui_server(ex, host="0.0.0.0", port=0)

            server = create_ui_server(ex, host="127.0.0.1", port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(f"{base}/api/workbench/status") as resp:
                    status = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(status["connected"])
                self.assertEqual(status["project"], str(ex.project))
                self.assertFalse(status["capabilities"]["conversation_wakeup"])
                self.assertEqual(status["counts"]["running"], 1)

                for headers in ({"Origin": "https://example.invalid"}, {"Host": "example.invalid"}):
                    forbidden = Request(f"{base}/api/workbench/status", headers=headers)
                    with self.assertRaises(HTTPError) as error:
                        urlopen(forbidden)
                    self.assertEqual(error.exception.code, 403)

                cross_origin = Request(f"{base}/api/workbench/recover", data=b'{}',
                    headers={"Content-Type": "application/json", "Origin": "https://example.invalid"})
                with self.assertRaises(HTTPError) as error:
                    urlopen(cross_origin)
                self.assertEqual(error.exception.code, 403)

                with urlopen(f"{base}/api/workbench/handoff") as resp:
                    handoff = json.loads(resp.read().decode("utf-8"))
                self.assertIn("t1", handoff["summary_text"])

                req = Request(
                    f"{base}/api/workbench/recover",
                    data=json.dumps({
                        "task_id": t1["id"],
                        "action": "requeue",
                        "reason": "ui test recover",
                        "expected_claim": ex.get(t1["id"])["claim"],
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(req) as resp:
                    rec = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(rec["ok"])
                self.assertEqual(rec["task"]["state"], "queued")

                # Recovering a queued task must return HTTP 400
                bad_req = Request(
                    f"{base}/api/workbench/recover",
                    data=json.dumps({
                        "task_id": t1["id"],
                        "action": "requeue",
                        "reason": "already queued",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad_req)
                self.assertEqual(ctx.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
