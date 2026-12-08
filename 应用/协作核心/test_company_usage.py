from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from company_usage import CompanyUsage, company


class CompanyUsageTests(unittest.TestCase):
    def test_repeated_counters_and_mirrored_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            day = date(2020, 1, 2)
            def write(path, rows):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
            def event(n, ts):
                return dict(type="event_msg", timestamp=ts, payload=dict(type="token_count", info=dict(
                    total_token_usage=dict(input_tokens=n, output_tokens=n//2))))
            before = "2020-01-01T15:59:59Z"
            midnight = "2020-01-01T16:00:00Z"
            after = "2020-01-02T15:59:59Z"
            cx = home/"sessions/2020/01/01/rollout.jsonl"
            write(cx, [dict(type="session_meta", payload=dict(id="s",model="gpt-6")),
                       event(100,before),event(110,midnight),event(110,after)])
            step = dict(source="MODEL", status="DONE", type="PLANNER_RESPONSE", step_index=1,
                        created_at=midnight, model="gateway/claude-test", input_tokens=0)
            for folder in ("antigravity", "antigravity-cli"):
                write(home/".gemini"/folder/"brain/id/.system_generated/logs/transcript.jsonl", [step])
            service = CompanyUsage(home,home/"sessions")
            first = service.today(day)
            self.assertEqual((first["calls"],first["input"],first["output"],first["complete"]), (2,10,5,1))
            self.assertEqual({c["company"] for c in first["companies"]}, {"OpenAI","Anthropic"})
            self.assertEqual(first,service.today(day))
            with cx.open("a") as f: f.write(json.dumps(event(120,after))+"\n")
            self.assertEqual(service.today(day)["calls"],3)

    def test_host_is_not_model_company(self):
        self.assertEqual(company("codex/claude-sonnet"),"Anthropic")
        self.assertEqual(company("hy4-flash-free"),"腾讯")
        self.assertEqual(company("gateway/private"),"未识别公司")

    def test_opencode_actual_completion_and_missing_meter(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path = home/".local/share/opencode/opencode.db"
            path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE session_message (id,type,time_created,data)")
                for kind in ("assistant","user"):
                    db.execute("INSERT INTO session_message VALUES (?,?,?,?)",
                               (kind,kind,0,json.dumps(dict(model=dict(id="gemini-4"),finish="stop",tokens=dict(output=0)))))
            report = CompanyUsage(home,home/"sessions").today(date(1970,1,1))
            self.assertEqual((report["calls"], report["input_known"], report["output_known"]), (1,0,1))
            self.assertEqual(report["companies"][0]["company"], "Google")

