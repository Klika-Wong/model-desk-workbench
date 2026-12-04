import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from call_ledger import CallLedger, comparison_key
from capture_opencode import capture


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.ledger = CallLedger(self.root)
        self.meta = dict(task_id="task",phase="implement",attempt=1,agent="fixture",model="fixture",
                         usage_profile="native-v1")

    def tearDown(self):
        self.temp.cleanup()

    def test_pending_is_not_accepted_and_missing_is_not_zero(self):
        self.ledger.begin("call",self.meta)
        self.assertIsNone(self.ledger.get("call")["result"])
        unknown=dict(id="a",metric="input_tokens",value=None,quality="unknown",source="fixture")
        zero=dict(id="b",metric="output_tokens",value=0,quality="actual",source="fixture")
        result=self.ledger.finish("call","completed",0,[unknown,zero])["result"]
        self.assertEqual([o["value"] for o in result["observations"]],[None,0])
        self.assertIsNone(self.ledger.get("call")["review"])

    def test_retry_is_idempotent_and_conflicts_refused(self):
        self.ledger.begin("call",self.meta)
        self.ledger.begin("call",dict(self.meta))
        with self.assertRaises(ValueError):
            self.ledger.begin("call",dict(self.meta,model="other"))
        self.ledger.finish("call","failed",10,[])
        self.ledger.finish("call","failed",10,[])
        with self.assertRaises(ValueError):
            self.ledger.finish("call","completed",10,[])
        self.assertEqual(len(self.ledger.export()["calls"]),1)

    def test_review_requires_result_and_is_immutable(self):
        self.ledger.begin("call",self.meta)
        with self.assertRaises(ValueError): self.ledger.review("call","accepted","a"*64)
        self.ledger.finish("call","completed",1,[])
        self.ledger.review("call","accepted","a"*64)
        with self.assertRaises(ValueError): self.ledger.review("call","rejected","b"*64)

    def test_unknown_controls_excluded_and_usage_profiles_separated(self):
        self.ledger.begin("call",self.meta)
        record=self.ledger.finish("call","completed",1,[])
        self.assertIsNone(comparison_key(record))
        controls={name:"a"*64 for name in ("task_digest","prompt_digest","rubric_digest","environment_digest")}
        self.ledger.begin("a",dict(self.meta,**controls,version="fixture-v1"))
        self.ledger.begin("b",dict(self.meta,**controls,model="other",usage_profile="other-native",version="fixture-v1"))
        a=self.ledger.finish("a","completed",1,[])
        b=self.ledger.finish("b","completed",1,[])
        self.assertEqual(comparison_key(a),comparison_key(b))
        self.assertNotEqual(comparison_key(a,usage=True),comparison_key(b,usage=True))

    def test_transcripts_bad_hashes_and_bool_counters_refused(self):
        for extra in ({"prompt":"not allowed"},{"response":"not allowed"},{"task_digest":"invalid"}):
            with self.assertRaises(ValueError): self.ledger.begin("call",dict(self.meta,**extra))
        self.ledger.begin("call",self.meta)
        with self.assertRaises(ValueError):
            self.ledger.finish("call","completed",1,[dict(id="a",metric="output_tokens",value=True,quality="actual",source="fixture")])

    def test_historical_duration_can_be_unknown(self):
        self.ledger.begin("call",dict(self.meta,record_origin="historical_import"))
        result=self.ledger.finish("call","completed",None,[])["result"]
        self.assertIsNone(result["duration_ms"])
        self.assertIsNone(result["cost"])
        self.assertIsNone(result["provider_request_count"])

    def test_capture_records_attempt_and_excludes_content(self):
        executable=self.root/"fixture.exe"; executable.write_text("fixture")
        task=self.root/"task.txt"; task.write_text("PRIVATE_PROMPT_FIXTURE")
        event=dict(type="step_finish",timestamp=1795815016934,sessionID="s",
                   part=dict(id="p",tokens=dict(input=1,output=2,cache=dict(write=3))))
        process=Mock(stdout=io.StringIO(json.dumps(event)))
        process.wait.return_value=0
        with patch("capture_opencode.subprocess.Popen",return_value=process):
            result=capture(executable,str(self.root),"fixture",task,self.root/"usage.jsonl")
        row=self.ledger.get(result["call_id"])
        self.assertEqual(row["result"]["outcome"],"completed")
        self.assertIsNone(row["review"])
        self.assertNotIn("PRIVATE_PROMPT_FIXTURE",json.dumps(row))
        self.assertTrue(any(o["metric"]=="cache_write_tokens" and o["value"]==3 for o in row["result"]["observations"]))

    def test_spawn_failure_still_records_terminal_attempt(self):
        executable=self.root/"fixture.exe"; executable.write_text("fixture")
        task=self.root/"task.txt"; task.write_text("fixture")
        with patch("capture_opencode.subprocess.Popen",side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                capture(executable,str(self.root),"fixture",task,self.root/"usage.jsonl")
        calls=self.ledger.export()["calls"]
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]["result"]["outcome"],"failed")


if __name__ == "__main__": unittest.main()
