from datetime import date, datetime
import io
import json
from pathlib import Path
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch

from company_usage import CompanyUsage, read_file
from v6_store import ZONE


def event(stamp, total):
    return dict(type="event_msg", timestamp=stamp, payload=dict(type="token_count", info=dict(
        total_token_usage=dict(input_tokens=total, output_tokens=total//2))))


class UsageResourcesTest(unittest.TestCase):
    def test_changed_native_database_failure_uses_transcript_and_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plugin = home / ".gemini/config/plugins/agy-powertools/lib/analytics.mjs"
            plugin.parent.mkdir(parents=True)
            plugin.touch()
            base = home / ".gemini/antigravity"
            db = base / "conversations/example.db"
            db.parent.mkdir(parents=True)
            db.touch()
            log = base / "brain/example/.system_generated/logs/transcript.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(json.dumps(dict(created_at="1970-01-01T00:00:00Z", type="PLANNER_RESPONSE",
                status="DONE", source="MODEL", step_index=1, input_tokens=23, output_tokens=1)), encoding="utf8")
            reader = CompanyUsage(home, home/"sessions")
            day = date(1970,1,1)
            with patch("company_usage.subprocess.run") as run:
                run.return_value.stdout = json.dumps([[["a",0,"","gemini",10,3,0,0,0,"success"]]])
                self.assertEqual(reader.today(day)["input"], 10)
                db.write_bytes(b"changed")
                run.return_value.stdout = "[null]"
                fallback = reader.today(day)
                self.assertIn("AntiGravity 数据库", fallback["errors"])
                with self.subTest(source="fallback"):
                    self.assertEqual((fallback["calls"], fallback["input"]), (1, 23))
                run.return_value.stdout = json.dumps([[["a",0,"","gemini",31,3,0,0,0,"success"]]])
                self.assertEqual(reader.today(day)["input"], 31)
                self.assertEqual(reader.today(day)["input"], 31)
                self.assertEqual(run.call_count, 3)
                db.unlink()
                self.assertEqual(reader.today(day)["input"], 23)
                self.assertEqual(reader.agy_files, {})

    def test_skip_long_body_uses_bounded_reads_and_preserves_next_event(self):
        class Stream(io.BytesIO):
            def readline(self, size=-1):
                if size < 0:
                    raise AssertionError("Unbounded read of an irrelevant body")
                return super().readline(size)
        raw = b'{"type":"response_item","text":"' + b'x'*(4*1024*1024) + b'"}\n'
        raw += json.dumps(event("2020-01-02T00:00:00Z", 20)).encode()+b'\n'
        with patch.object(Path, "open", return_value=Stream(raw)):
            tracemalloc.start()
            try:
                row, = read_file(Path("/sessions/test.jsonl"), "Codex").values()
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        self.assertEqual((row.inp, row.out), (20, 10))
        self.assertLess(peak, 512*1024, "An ignored 4 MB body must not be retained in memory")

    def test_day_cache_keeps_counter_baseline_and_reloads_wider_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            source = home/"sessions/2020/01/01/test.jsonl"
            source.parent.mkdir(parents=True)
            records = [event("2020-01-01T10:00:00Z", 100), event("2020-01-02T10:00:00Z", 140)]
            source.write_text(''.join(json.dumps(row)+'\n' for row in records), encoding="utf8")
            reader = CompanyUsage(home, home/"sessions")
            self.assertEqual(reader.today(date(2020,1,2))["input"], 40)
            self.assertEqual(sum(len(v[1]) for v in reader.files.values()), 1)
            rows, errors = reader._records(date(2020,1,1), date(2020,1,3))
            self.assertEqual(len(rows), 2)
            self.assertFalse(errors)
            with patch("company_usage.read_file", side_effect=AssertionError("Subset must reuse cache")):
                self.assertEqual(reader.today(date(2020,1,2))["input"], 40)
            source.unlink()
            self.assertEqual(reader.today(date(2020,1,2))["calls"], 0)
            self.assertEqual(reader.files, {})

    def test_partial_meter_line_is_retried_and_range_can_move(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            source=home/"sessions/2020/01/01/test.jsonl"
            source.parent.mkdir(parents=True)
            raw=json.dumps(event("2020-01-02T10:00:00Z",20))
            source.write_text(raw[:-3], encoding="utf8")
            reader=CompanyUsage(home,home/"sessions")
            self.assertEqual(reader.today(date(2020,1,2))["calls"],0)
            with source.open('a',encoding='utf8') as f:
                f.write(raw[-3:]+'\n')
            self.assertEqual(reader.today(date(2020,1,2))["calls"],1)
            self.assertEqual(reader.today(date(2020,1,1))["calls"],0)
            self.assertEqual(reader.today(date(2020,1,2))["calls"],1)

    def test_latest_duplicate_outside_range_still_overrides_earlier_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"test.jsonl"
            def row(stamp):
                return dict(timestamp=stamp, providerData=dict(messageId="same",usage=dict(inputTokens=5)))
            source.write_text('\n'.join(json.dumps(row(stamp)) for stamp in
                ("2020-01-02T10:00:00Z","2020-01-03T10:00:00Z")),encoding='utf8')
            self.assertEqual(read_file(source,"WorkBuddy",datetime(2020,1,2,tzinfo=ZONE),
                                       datetime(2020,1,3,tzinfo=ZONE)),{})


if __name__ == "__main__":
    unittest.main()
