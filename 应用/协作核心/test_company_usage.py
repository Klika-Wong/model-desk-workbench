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


    def test_opencode_schema_migration_compaction_and_disjoint_meters(self):
        from datetime import datetime
        from company_usage import opencode_rows
        from v6_store import ZONE
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "opencode.db"
            tokens = dict(input=14, output=11, reasoning=7, cache=dict(read=40, write=5))
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE session_message (id,type,time_created,data)")
                db.execute("CREATE TABLE message (id,time_created,data)")
                def insert(identity, role, body):
                    db.execute("INSERT INTO session_message VALUES(?,?,0,?)", (identity,role,json.dumps(body)))
                insert("c","compaction",dict(status="completed",tokens=tokens))
                insert("pending","assistant",dict(tokens=dict(input=0,output=0)))
                insert("partial","assistant",dict(tokens=dict(input=2)))
                insert("failed","assistant",dict(finish="error"))
                def legacy(identity, reported):
                    data = dict(role="assistant",finish="stop",tokens=tokens | dict(total=reported))
                    db.execute("INSERT INTO message VALUES(?,0,?)", (identity,json.dumps(data)))
                legacy("c",70)  # V2 representation wins across overlapping migrations.
                legacy("included",70)  # input + cache + output; reasoning already included.
                legacy("separate",77)
            rows = opencode_rows(path,datetime(1969,12,31,tzinfo=ZONE),datetime(1970,1,2,tzinfo=ZONE))
            self.assertEqual(len(rows),5)
            def meters(identity):
                row=rows["OpenCode","",identity]
                return row.inp,row.out
            self.assertEqual(meters("c"),(59,18))
            self.assertEqual(meters("partial"),(2,None))
            self.assertEqual(meters("failed"),(None,None))
            self.assertEqual(meters("included"),(59,11))
            self.assertEqual(meters("separate"),(59,18))

    def test_opencode_distinct_databases_deduplicate_and_record_source_errors(self):
        import os
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xdg = home / "xdg"
            default = home / ".local/share/opencode/opencode.db"
            alternate = xdg / "opencode/opencode.db"
            for path, ids in ((default,["one","both"]),(alternate,["two","both"])):
                path.parent.mkdir(parents=True)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("CREATE TABLE session_message(id,type,time_created,data)")
                    for identity in ids:
                        db.execute("INSERT INTO session_message VALUES(?,'assistant',0,?)",
                                   (identity,json.dumps(dict(finish="stop",tokens=dict(input=1,output=2)))))
            (alternate.parent/"broken.db").write_bytes(b"invalid fixture")
            with patch.dict(os.environ,{"XDG_DATA_HOME":str(xdg),"OPENCODE_DB":"broken.db"}):
                result = CompanyUsage(home,home/"sessions").today(date(1970,1,1))
            self.assertEqual(result["calls"],3)
            self.assertEqual(result["input"],3)
            self.assertEqual(result["output"],6)
            self.assertIn("OpenCode",result["errors"])

    def test_native_inclusive_meters_do_not_add_subsets_twice(self):
        from company_usage import read_file
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ts = "2026-12-11T01:00:00Z"
            path = root / "claude.jsonl"
            path.write_text(json.dumps(dict(type="assistant", timestamp=ts, message=dict(id="c",model="c",usage=dict(
                input_tokens=3,cache_read_input_tokens=9,cache_creation_input_tokens=2,output_tokens=5)))), encoding="utf8")
            row, = read_file(path,"Claude Code").values()
            self.assertEqual((row.inp,row.out,row.cache),(14,5,9))
            gem = root / "g/chats/s.json"
            gem.parent.mkdir(parents=True)
            gem.write_text(json.dumps(dict(messages=[dict(type="gemini",id=str(n),model="g",timestamp=ts,
                tokens=dict(input=7,output=10,cached=5,thoughts=2,tool=1,total=total))
                for n,total in enumerate((20,17))])),encoding="utf8")
            matched, overlap = read_file(gem,"Gemini CLI").values()
            self.assertEqual((matched.inp,matched.out,matched.cache,matched.reasoning),(8,12,5,2))
            self.assertEqual((overlap.inp,overlap.out),(7,10))
            path.write_text(json.dumps(dict(timestamp=ts,sessionId="s",providerData=dict(messageId="m",model="w",
                rawUsage=dict(prompt_tokens=7,completion_tokens=11,total_tokens=18,cache_read_input_tokens=3,
                              completion_thinking_tokens=5)))), encoding="utf8")
            row, = read_file(path,"WorkBuddy").values()
            self.assertEqual((row.inp,row.out,row.cache,row.reasoning),(7,11,3,5))

    def test_powertools_counts_cache_in_input_once_in_each_supported_source(self):
        from unittest.mock import patch
        from subprocess import CompletedProcess
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            lib=home/".gemini/config/plugins/agy-powertools/lib"
            lib.mkdir(parents=True)
            (lib/"analytics.mjs").touch()
            base=home/".gemini/antigravity"
            db=base/"conversations/live.db"
            db.parent.mkdir(parents=True); db.touch()
            archive=base/"plugin_data/agy-powertools/usage-history-cache.json"
            archive.parent.mkdir(parents=True)
            archive.write_text(json.dumps([dict(id="archive",conversationId="archive",timestampMs=0,
                inputTokens=8,cacheReadTokens=20,outputTokens=4,thinkingTokens=3)]),encoding="utf8")
            transcript=base/"brain/transcript/.system_generated/logs/transcript.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(json.dumps(dict(created_at="1970-01-01T00:00:00Z",type="PLANNER_RESPONSE",
                status="DONE",source="MODEL",step_index=1,input_tokens=2,cache_read_tokens=3,output_tokens=1,
                reasoning_tokens=1)),encoding="utf8")
            events=[[["db",0,"","gemini",10,3,50,2,0,"success"]]]
            with patch("company_usage.subprocess.run",return_value=CompletedProcess([],0,stdout=json.dumps(events))):
                report=CompanyUsage(home,home/"sessions").today(date(1970,1,1))
            self.assertEqual((report["calls"],report["input"],report["output"],report["errors"]),(3,93,8,[]))
