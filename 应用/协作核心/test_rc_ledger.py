"""Offline acceptance of legacy ledger reads, upgrades and task benefit eligibility."""
import json
from datetime import datetime
import sqlite3
import unittest

import test_task_benefit as fixtures
from benefits.estimate import estimate
from usage_atlas import usage_atlas
from v6_store import V6Store


class CandidateChecks(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.TaskBenefitTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_only_accepted_run_claims_savings(self):
        f = self.fixture
        for i in range(3):
            f.native(str(i), 100)
        f.collector.collect_codex()
        f.call("cheap", 10)
        for state in ("failed", "cancelled", "rejected", "accepted"):
            def change(run):
                run["state"] = run["stages"][0]["state"] = state
            f.store.mutate_run(f.rid, change)
            result = estimate(f.store, f.rid)
            self.assertEqual((result["tokens"], result["baseline"]), (10, 100))
            self.assertEqual(result["saving"], 90 if state == "accepted" else None, state)

    def test_read_only_legacy_then_upgrade_and_reopen(self):
        root = self.fixture.root / "legacy"
        directory = root / ".workbench-connector"
        directory.mkdir(parents=True)
        path = directory / "exchange.sqlite3"
        totals = dict(input_tokens=100, output_tokens=30, cache_read_tokens=5, reasoning_tokens=2)
        baseline = dict(input_tokens=70, output_tokens=20, cache_read_tokens=2, reasoning_tokens=1)
        stamp = "2026-12-10T03:00:00Z"
        meta = dict(task_id="fixture", phase="plan", attempt=1, agent="codex", model="fixture", usage_profile="v6-native-stream")
        result = json.dumps(dict(outcome="completed",observations=[
            dict(id="one",source="codex-native",metric=k,value=v,quality="actual") for k,v in totals.items()]))
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE call_records(id TEXT PRIMARY KEY,metadata TEXT NOT NULL,recorded_at TEXT NOT NULL,result TEXT,review TEXT)")
            db.execute("INSERT INTO call_records VALUES(?,?,?,?,NULL)",("dialog-one",json.dumps(meta),stamp,result))
        roots = [dict(name="legacy",path=str(root))]
        q = dict(month="2026-12",day="2026-12-10",project=str(root))
        def verify(inp,out):
            plain = usage_atlas(roots,q)
            self.assertEqual((plain["calls"][0]["input"],plain["calls"][0]["output"]), (inp,out))
            self.assertEqual(plain["projects"][0]["days"][0]["input"],inp)
            for view in ("hours","contributions"):
                graph = usage_atlas(roots,dict(q,view=view,metric="input_tokens"))
                row = graph["hours"][0] if view=="hours" else graph["projects"][0]["days"][0]
                self.assertEqual((row["calls"],row["value"]),(1,inp))
        verify(100,30)
        store = V6Store(root)
        store.ledger.record_codex_resume_baseline("dialog-one",totals,baseline)
        verify(30,10)
        V6Store(root)
        verify(30,10)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute("SELECT result FROM call_records").fetchone()[0],result)
