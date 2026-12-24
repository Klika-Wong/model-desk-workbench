"""Offline regression coverage for inherited approval history and live deltas."""
import json
from pathlib import Path
import tempfile
import unittest

from company_usage import read_file
from v6_collector import NativeCollector
from v6_store import V6Store


class GuardianMeterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "sessions" / "case.jsonl"
        self.path.parent.mkdir()
        self.project = self.root / "p"
        self.project.mkdir()
        self.meta = dict(type="session_meta", payload=dict(id="test", cwd=str(self.project),
                         model="codex-auto-review", source={"subagent":{"other":"guardian"}},
                         subagent_history_start_ordinal=2))
        self.compact = dict(type="compacted",payload={})
        self.start = dict(type="event_msg",payload=dict(type="task_started"))

    @staticmethod
    def meter(total, last, day=1):
        return dict(type="event_msg",timestamp=f"2026-12-{day:02d}T00:00:00Z",
                    payload=dict(type="token_count",info=dict(
                        total_token_usage=dict(input_tokens=total,output_tokens=total//10),
                        last_token_usage=dict(input_tokens=last,output_tokens=last//10))))

    def append(self, *rows):
        with self.path.open("a",encoding="utf8") as stream:
            for r in rows:
                stream.write(json.dumps(r)+"\n")

    def inputs(self):
        return [r.inp for r in read_file(self.path,"Codex").values()]

    def test_pre_task_history_is_a_baseline_even_across_filesystem_updates(self):
        store = V6Store(self.project, hosts_override={"codex":True})
        collector = NativeCollector(store,sessions_root=self.path.parent)
        self.append(self.meta, self.compact)
        self.assertEqual(collector.collect_codex(),0)
        self.append(self.meter(120,30))
        self.assertEqual(self.inputs(),[])
        self.assertEqual(collector.collect_codex(),0)
        self.append(self.start, self.meter(140,20,2), self.meter(140,20,2), self.compact, self.meter(160,20,2))
        self.assertEqual(self.inputs(),[20,20])
        self.assertEqual(collector.collect_codex(),2)
        self.assertEqual(collector.collect_codex(),0)
        calls = store.ledger.export()["calls"]
        self.assertEqual([o["value"] for r in calls for o in r["result"]["observations"]
                          if o["metric"]=="input_tokens"],[20,20])

    def test_non_guardian_and_legacy(self):
        for change in ("main","legacy","no_compaction","already_started"):
            with self.subTest(change):
                meta = json.loads(json.dumps(self.meta))
                if change=="main":
                    meta["payload"]["source"]="vscode"
                if change=="legacy":
                    del meta["payload"]["subagent_history_start_ordinal"]
                self.path.write_text("",encoding="utf8")
                self.append(meta)
                if change=="already_started":
                    self.append(self.start)
                if change!="no_compaction":
                    self.append(self.compact)
                self.append(self.meter(100,30))
                self.assertEqual(self.inputs(),[30])

