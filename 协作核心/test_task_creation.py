"""Controller acceptance of task creation, retry deduplication and HTTP boundary."""
import concurrent.futures
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from project_connector import ConnectorError, Exchange
from workbench_ui import create_ui_server


class TaskCreationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / "note.md").write_text("evidence\n", encoding="utf-8")
        (self.root / "工作台新界面").mkdir()
        self.exchange = Exchange(self.root)
        self.spec = dict(request_id="same-submission", title="定向任务", goal="检查普通文档",
                         files=["note.md"], acceptance=["独立确认文档内容"])

    def tearDown(self):
        self.temp.cleanup()

    def test_retries_return_same_task_even_after_source_changes(self):
        original = self.exchange.enqueue(**self.spec)
        (self.root / "note.md").unlink()
        self.assertEqual(self.exchange.enqueue(**self.spec)["id"], original["id"])
        self.assertEqual(len(self.exchange.list_tasks()), 1)
        self.assertEqual(original["state"], "queued")
        self.assertIsNone(original["worker"])

    def test_changed_content_with_same_identifier_refused(self):
        original = self.exchange.enqueue(**self.spec)
        with self.assertRaises(ConnectorError):
            self.exchange.enqueue(**dict(self.spec, title="changed"))
        self.assertEqual(self.exchange.get(original["id"])["body"]["title"], self.spec["title"])

    def test_simultaneous_retries_create_exactly_one_task(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: self.exchange.enqueue(**self.spec), range(4)))
        self.assertEqual(len({item["id"] for item in results}), 1)
        self.assertEqual(len(self.exchange.list_tasks()), 1)

    def test_deduplication_survives_restart(self):
        original = self.exchange.enqueue(**self.spec)
        self.assertEqual(Exchange(self.root).enqueue(**self.spec)["id"], original["id"])

    def test_failure_does_not_consume_submission_identifier(self):
        from evidence import EvidenceError
        with self.assertRaises(EvidenceError):
            self.exchange.enqueue(**dict(self.spec, files=["missing.md"]))
        self.assertEqual(self.exchange.enqueue(**self.spec)["state"], "queued")

    def test_http_create_retry_invalid_fields_and_cross_origin(self):
        server = create_ui_server(self.exchange, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"

        def post(body, headers=None):
            request = Request(base + "/api/workbench/tasks", data=json.dumps(body).encode(),
                headers=headers or {"Content-Type": "application/json"})
            return urlopen(request, timeout=5)

        try:
            with post(self.spec) as response:
                self.assertEqual(response.status, 201)
                task = json.load(response)["task"]
            with post(self.spec) as response:
                self.assertEqual(json.load(response)["task"]["id"], task["id"])
            cases = [(dict(self.spec, request_id="new", files=["../note.md"]), None, 400),
                     (dict(self.spec, unexpected=True), None, 400),
                     (dict(self.spec, title=" "), None, 400),
                     (self.spec, {"Content-Type": "text/plain"}, 415),
                     (self.spec, {"Content-Type": "application/json", "Origin": "https://example.invalid"}, 403)]
            for body, headers, expected in cases:
                with self.subTest(expected=expected, body=body):
                    with self.assertRaises(HTTPError) as error:
                        post(body, headers)
                    self.assertEqual(error.exception.code, expected)
            self.assertEqual(len(self.exchange.list_tasks()), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
