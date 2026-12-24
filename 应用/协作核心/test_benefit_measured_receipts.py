"""Reconcile benefit and atlas reads without live models or project data."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from starlette.testclient import TestClient
from v6_server import create_app


class BenefitMeasuredReceipts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.app = create_app(self.root)
        self.client = self.enterContext(TestClient(self.app, base_url="http://127.0.0.1"))
        self.client.headers["X-WB-Nonce"] = self.app.state.auth_nonce
        self.store = self.app.state.service.context()["store"]
        self.ledger = self.store.ledger
        self.run = self.store.create_run(dict(stages=[dict(host="codex", model="fixture",
                                                           prompt="offline metering fixture")]))["run_id"]

    def write_call(self, cid, task, host, counts):
        self.ledger.begin(cid, dict(task_id=task, phase="plan", attempt=1, agent=host,
                                    model="fixture", usage_profile="v6-native-stream"))
        self.ledger.finish(cid, "completed", 10, [
            dict(id=cid+":"+key, metric=key, value=value, quality="unknown" if value is None else "actual",
                 source=host+"-native") for key,value in counts.items()])

    def raw(self, cid):
        with self.ledger.exchange.connect() as db:
            return db.execute("SELECT result FROM call_records WHERE id=?", (cid,)).fetchone()[0]

    def get(self, path, **params):
        res = self.client.get("/api/v6/"+path, params=dict(project=str(self.root), **params))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def assert_read_views_agree(self, cid, benefit_url, expected):
        frozen = self.raw(cid)
        benefit = self.get(benefit_url)
        self.assertEqual(benefit["calls"], 1)
        self.assertEqual(benefit["tokens"], expected)
        self.assertEqual(benefit["by_model"][0]["tokens"], expected)
        month = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m")
        rows = self.get("usage/atlas", month=month, source="workbench")["calls"]
        row = next(r for r in rows if r["id"] == cid)
        amount = row["input"] + row["output"] if row["input"] is not None and row["output"] is not None else None
        self.assertEqual(amount, expected)
        self.assertEqual(self.raw(cid), frozen, "read-only estimation must not rewrite raw observations")

    def test_run_benefit_applies_codex_legacy_resume_correction(self):
        cid = "dialog-codex"
        raw = dict(input_tokens=100, output_tokens=50, reasoning_tokens=0, cache_read_tokens=0)
        self.write_call(cid, self.run, "codex", raw)
        self.ledger.record_codex_resume_baseline(cid, raw,
            dict(input_tokens=80, output_tokens=35, reasoning_tokens=0, cache_read_tokens=0))
        self.assert_read_views_agree(cid, "runs/"+self.run+"/benefit", 35)

    def test_run_benefit_reads_workbuddy_supplement(self):
        cid = "dialog-workbuddy"
        self.write_call(cid, self.run, "workbuddy", dict(input_tokens=None, output_tokens=None))
        self.ledger.record_workbuddy_usage(cid, dict(input_tokens=9, output_tokens=3))
        self.assert_read_views_agree(cid, "runs/"+self.run+"/benefit", 12)

    def test_connector_benefit_preserves_measured_zero(self):
        (self.root / "proof.txt").write_text("synthetic fixture", encoding="utf8")
        task = self.ledger.exchange.enqueue("fixture", "verify tokens", ["proof.txt"], ["proof exists"])
        cid = "dialog-zero"
        self.write_call(cid, task["id"], "workbuddy", dict(input_tokens=None, output_tokens=None))
        self.ledger.record_workbuddy_usage(cid, dict(input_tokens=0, output_tokens=0))
        self.assert_read_views_agree(cid, "workspace/cooperative-tasks/"+task["id"]+"/benefit", 0)

    def test_partial_correction_remains_unknown(self):
        cid = "dialog-partial"
        self.write_call(cid, self.run, "workbuddy", dict(input_tokens=None, output_tokens=None))
        self.ledger.record_workbuddy_usage(cid, dict(input_tokens=2))
        self.assert_read_views_agree(cid, "runs/"+self.run+"/benefit", None)


if __name__ == "__main__":
    unittest.main()
