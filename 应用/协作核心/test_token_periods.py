"""Read-only V6 atlas totals across sources, projects, UTC+8 boundaries and missing metering."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient

from company_usage import CompanyUsage
from token_periods import period_starts, token_report
from datetime import date
from v6_server import create_app


class TokenPeriodTests(unittest.TestCase):
    def test_three_sources_and_scoped_cross_year_week(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            host = home / "service"
            host.mkdir()
            demo, other = home / "Demo", home / "Other"
            records = [
                # Sunday immediately before the relevant week, Monday, midnight SG Jan 1, Jan 2.
                (demo, "sunday", "2025-12-28T15:59:59Z", 100, 10),
                (demo, "monday", "2025-12-28T16:00:00Z", 11, 2),
                (demo, "jan1", "2025-12-31T16:00:00Z", 3, 4),
                (demo, "missing", "2026-01-01T16:00:00Z", 2, None),
                (other, "zero", "2026-01-01T16:00:01Z", 0, 0),
                (other, "future", "2026-01-02T16:00:00Z", 200, 200),
            ]
            for project in (demo, other):
                db = project / ".workbench-connector" / "exchange.sqlite3"
                db.parent.mkdir(parents=True)
                with closing(sqlite3.connect(db)) as conn, conn:
                    conn.execute("CREATE TABLE call_records(id,recorded_at,metadata,result)")
                    for root, identity, stamp, inp, out in records:
                        if root != project:
                            continue
                        for source, multiplier in (("workbench", 2), ("codex-native-jsonl", 3)):
                            observations = [dict(metric=key, quality="actual", value=n * multiplier)
                                            for key, n in (("input_tokens", inp), ("output_tokens", out)) if n is not None]
                            observations += [dict(metric="output_tokens", quality="estimated", value=70),
                                             dict(metric="cache_read_tokens", quality="actual", value=100)]
                            conn.execute("INSERT INTO call_records VALUES(?,?,?,?)", (source + identity, stamp,
                                json.dumps(dict(agent="test", model="test", record_origin=source)),
                                json.dumps(dict(observations=observations))))
            feed = home / ".workbuddy/projects/fixture/log.jsonl"
            feed.parent.mkdir(parents=True)
            events = [dict(timestamp=stamp, sessionId="session", cwd=str(project),
                           providerData=dict(model="test", messageId=identity, rawUsage=dict(
                               prompt_tokens=inp, completion_tokens=out, cache_read_input_tokens=50)))
                      for project, identity, stamp, inp, out in records]
            feed.write_text("\n".join(json.dumps(e) for e in events + events[-1:]), encoding="utf-8")
            roots = [dict(path=str(p),name=p.name) for p in (demo,other)]
            app = create_app(host, hosts_override={})
            service = app.state.service
            service.company_usage = CompanyUsage(home, home / "sessions", lambda: roots)
            with patch.object(service, "roots", return_value=roots), TestClient(app,base_url="http://127.0.0.1") as client:
                client.headers["X-WB-Nonce"] = app.state.auth_nonce
                def totals(source, day="2026-01-02", **params):
                    response = client.get("/api/v6/usage/atlas",params=dict(
                        view="token-totals", source=source, day=day, month=day[:7], **params))
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["as_of"], day)
                    if source == "live":
                        payload = response.json()
                        for name, period in payload["periods"].items():
                            contributions = [item["periods"][name]["total"] for item in payload["by_host"]]
                            self.assertEqual(period["total"], sum(v for v in contributions if v is not None))
                        if payload["periods"]["week"]["calls"]:
                            self.assertEqual([item["host"] for item in payload["by_host"]], ["WorkBuddy"])
                    return response.json()["periods"]
                for source, k in (("live",1),("workbench",2),("native",3)):
                    periods = totals(source, project=str(demo))
                    self.assertEqual(periods["week"], dict(start="2025-12-29", end="2026-01-02", calls=3,
                        input=16*k,output=6*k,total=22*k,partial=True))
                    self.assertEqual(periods["month"]["total"],9*k)
                    self.assertEqual(periods["today"]["output"],None)
                    self.assertEqual(periods["today"]["total"],2*k)
                    self.assertEqual(totals(source)["today"]["calls"],2)
                    self.assertEqual(totals(source, project=str(other))["today"]["partial"],False)
                    self.assertEqual(totals(source, "2026-02-02")["week"]["total"],0)
                    self.assertEqual(totals(source, "2026-02-02")["week"]["start"],"2026-02-02")
                # A corrupt registered ledger makes the source incomplete even when no reading exists.
                (other / ".workbench-connector/exchange.sqlite3").write_bytes(b"fixture")
                broken = totals("workbench", project=str(other))["today"]
                self.assertTrue(broken["partial"])
                self.assertIsNone(broken["total"])

    def test_all_unmeasured_is_distinct_from_a_measured_zero(self):
        row = dict(day="2024-02-29", calls=1, input=None, output=None, measured_input=0, measured_output=0)
        starts = period_starts(date.fromisoformat(row["day"]))
        today = token_report(starts,[row],False)["periods"]["today"]
        self.assertTrue(today["partial"])
        self.assertIsNone(today["total"])
        zero = token_report(starts,[row | dict(input=0, measured_input=1)],False)["periods"]["today"]
        self.assertTrue(zero["partial"])
        self.assertEqual(zero["total"],0)
