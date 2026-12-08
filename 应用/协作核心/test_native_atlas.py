from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest

from company_usage import CompanyUsage
from native_atlas import native_atlas


class NativeAtlasTests(unittest.TestCase):
    def test_year_boundary_drilldown_billing_and_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            project = home / "project"
            feed = home / ".workbuddy/projects/a/log.jsonl"
            feed.parent.mkdir(parents=True)
            reader = CompanyUsage(home, home/"sessions", lambda: [dict(path=str(project), name="Demo")])

            def append(identity, time, credit):
                usage = dict(prompt_tokens=20, completion_tokens=2)
                if credit is not None:
                    usage["credit"] = credit
                with feed.open("a", encoding="utf8") as f:
                    event = dict(timestamp=time, sessionId="a", cwd=str(project / "child"),
                        providerData=dict(model="gateway/claude", messageId=identity, rawUsage=usage))
                    f.write(json.dumps(event) + "\n")
            def graph(year):
                return native_atlas(reader, dict(month=f"{year}-01", view="contributions"))
            append("prev","2025-12-31T15:59:59Z",0)
            self.assertEqual(graph(2026)["billing"], [])
            append("new","2025-12-31T16:00:00Z",1.5)
            append("missing","2025-12-31T16:01:00Z",None)
            append("new","2025-12-31T16:00:00Z",1.5)
            annual = graph(2026)
            self.assertEqual(annual["billing"], [dict(company="Anthropic",amounts={"WorkBuddy 积分":1.5},missing=1,calls=2)])
            self.assertEqual(graph(2025)["billing"][0]["amounts"], {"WorkBuddy 积分":0})
            self.assertEqual(annual["projects"][0]["days"][0]["calls"],2)
            opts = dict(month="2026-01", day="2026-01-01", project=str(project))
            detail = native_atlas(reader, opts | dict(hour=0))
            self.assertEqual(len(detail["calls"]),2)
            append("next-day","2026-01-02T00:01:00Z",2)
            report = native_atlas(reader, opts | dict(view="hours", metric="output_tokens"))
            self.assertEqual(report["billing"],annual["billing"])
            self.assertEqual(graph(2026)["billing"][0]["calls"],3)
            self.assertEqual(native_atlas(reader, opts | dict(view="hours",day="2026-01-03"))["billing"],[])
            h = report["hours"][0]
            self.assertEqual((h["hour"],h["value"],h["measured"]),(0,4,2))
            self.assertEqual(reader.today(date(2026,1,1))["calls"],2)

    def test_gemini_meter_and_claude_attempts(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            gem = home/".gemini/tmp/abc/chats/session-x.json"
            gem.parent.mkdir(parents=True)
            (gem.parents[1]/".project_root").write_text(str(home),encoding="utf8")
            stamp = "2024-02-29T10:00:00Z"
            gem.write_text(json.dumps(dict(sessionId="s",messages=[
                dict(type="gemini",id="m",model="gemini-pro",timestamp=stamp,tokens=dict(input=3,output=0))])),encoding="utf8")
            claude = home/".claude/projects/x/test.jsonl"
            claude.parent.mkdir(parents=True)
            claude.write_text(json.dumps(dict(type="api-request",id="a",sessionId="c",timestamp=stamp,
                params=dict(model="claude-test"))) + "\n",encoding="utf8")
            reader = CompanyUsage(home,home/"sessions")
            h = native_atlas(reader, dict(month="2024-02",day="2024-02-29",view="hours",metric="output_tokens"))
            values = {r["host"]:(r["calls"],r["value"]) for r in h["hours"]}
            self.assertEqual(values,{"Claude Code":(1,None),"Gemini CLI":(1,0)})

    def test_powertools_history_precedes_transcript_for_archived_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            base = home/".gemini/antigravity"
            archive = base/"plugin_data/agy-powertools/usage-history-cache.json"
            archive.parent.mkdir(parents=True)
            archive.write_text(json.dumps([dict(id="request",conversationId="chat",model="gemini",
                timestampMs=0,inputTokens=8,outputTokens=3,status="success")]),encoding="utf8")
            transcript = base/"brain/chat/.system_generated/logs/transcript.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(json.dumps(dict(step_index=1,type="PLANNER_RESPONSE",source="MODEL",
                status="DONE",created_at="1970-01-01T00:00:00Z",model="gemini"))+"\\n",encoding="utf8")
            report = CompanyUsage(home,home/"sessions").today(date(1970,1,1))
            self.assertEqual((report["calls"],report["input"],report["output"]), (1,8,3))

    @unittest.skipUnless(os.name == "nt","Windows directory identity")
    def test_project_identity_across_periods(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            feed = home/".workbuddy/projects/p/log.jsonl"
            feed.parent.mkdir(parents=True)
            events = [dict(cwd=str(home/name),sessionId="s",timestamp=stamp,providerData=dict(
                messageId=str(i),model="claude",rawUsage=dict(credit=1))) for i,(name,stamp) in enumerate([
                    ("AtlasProject","2026-01-01T12:00:00Z"), ("ATLASPROJECT","2026-12-07T12:00:00Z")])]
            feed.write_text("".join(json.dumps(e)+"\n" for e in events),encoding="utf8")
            reader = CompanyUsage(home,home/"sessions")
            daily = native_atlas(reader,dict(month="2026-12",day="2026-12-07",view="hours"))
            annual = native_atlas(reader,dict(month="2026-01",view="contributions"))
            self.assertEqual(annual["projects"][0]["path"],daily["hours"][0]["project"])
            for project in (str(home/"AtlasProject"),str(home/"ATLASPROJECT")):
                details = native_atlas(reader,dict(month="2026-12",day="2026-12-07",project=project))
                self.assertEqual(len(details["calls"]),1)
