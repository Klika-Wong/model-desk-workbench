"""A settled job can supply route evidence even if the transcript is unavailable."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import workbuddy_jobs


class JobTranscriptEvidence(unittest.TestCase):
    def test_last_observed_route_survives_poll_failure(self):
        for observed_at in ("created", "running"):
            with self.subTest(observed_at=observed_at), tempfile.TemporaryDirectory() as folder:
                requests = []
                route = dict(model="fixture-v2", effort="high")

                @contextmanager
                def open_fixture(req, **kwargs):
                    requests.append((req.method, req.selector))
                    if req.method == "POST":
                        job = dict(id="sample", **(route if observed_at == "created" else {}))
                    elif observed_at == "running" and len(requests) == 2:
                        job = dict(id="sample", settled=False, state="running", **route)
                    else:
                        raise TimeoutError("fictional polling failure")
                    yield io.BytesIO(json.dumps(dict(job=job)).encode())

                ledger = Mock()
                with patch.object(workbuddy_jobs, "prepare_stage_prompt", return_value=("GATEWAY_OK", {})), \
                        patch.object(workbuddy_jobs, "discover_gateway",
                                     return_value=("http://127.0.0.1:1", "fictional")), \
                        patch.object(workbuddy_jobs.urllib.request, "build_opener",
                                     return_value=Mock(open=open_fixture)), \
                        patch.object(workbuddy_jobs.time, "sleep"), \
                        patch.object(workbuddy_jobs, "CallLedger", return_value=ledger):
                    result = workbuddy_jobs.run_workbuddy_job_stage(Path(folder),
                        dict(goal_id="fixture", stage_id="s1", model="fixture-v1", effort="medium"), None)
                self.assertEqual(result["applied_config"], dict(host="workbuddy", **route))
                self.assertEqual(ledger.finish.call_args.kwargs["route"]["applied_config"],
                                 result["applied_config"])
                self.assertFalse(result["ok"])
                self.assertTrue(result["result_unknown"])
                self.assertEqual(result["diagnostics"]["phase"], "poll")
                self.assertEqual(sum(method == "POST" for method, _ in requests), 1)

    def test_reported_route_survives_failing_or_invalid_transcript(self):
        for value in (TimeoutError("fixture transcript timeout"), b"not JSON"):
            with self.subTest(transcript=type(value).__name__), tempfile.TemporaryDirectory() as folder:
                requests = []

                @contextmanager
                def open_fixture(req, **kwargs):
                    path = req.selector
                    requests.append((req.method, path))
                    if path.endswith("/transcript"):
                        if isinstance(value, Exception):
                            raise value
                        yield io.BytesIO(value)
                    elif req.method == "POST":
                        yield io.BytesIO(b'{"job":{"id":"sample"}}')
                    else:
                        yield io.BytesIO(json.dumps({"job": {"id": "sample", "settled": True, "state": "done",
                                           "model": "fixture-v2", "effort": "high"}}).encode())

                ledger = Mock()
                with patch.object(workbuddy_jobs, "prepare_stage_prompt", return_value=("GATEWAY_OK", {})), \
                        patch.object(workbuddy_jobs, "discover_gateway",
                                     return_value=("http://127.0.0.1:1", "fictional")), \
                        patch.object(workbuddy_jobs.urllib.request, "build_opener",
                                     return_value=Mock(open=open_fixture)), \
                        patch.object(workbuddy_jobs, "CallLedger", return_value=ledger):
                    result = workbuddy_jobs.run_workbuddy_job_stage(Path(folder),
                        {"goal_id":"fixture","stage_id":"s1","model":"fixture-v1","effort":"medium"}, None)
                self.assertEqual(result["applied_config"], {"host":"workbuddy","model":"fixture-v2","effort":"high"})
                self.assertEqual(ledger.finish.call_args.kwargs["route"]["applied_config"], result["applied_config"])
                self.assertFalse(result["ok"])
                self.assertEqual(result["output"], "")
                self.assertEqual(result["diagnostics"]["phase"], "transcript")
                self.assertEqual(requests, [("POST","/api/v1/jobs"),("GET","/api/v1/jobs/sample"),
                                            ("GET","/api/v1/jobs/sample/transcript")])


if __name__ == "__main__":
    unittest.main()
