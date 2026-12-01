"""Independent checks of read-only, bounded, task-owned context history."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from project_connector import ConnectorError, Exchange
from workbench_ui import create_ui_server


class ContextAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        (self.root / '工作台新界面').mkdir()
        (self.root / 'PROJECT_CONTEXT.md').write_text('# Fixture\n\nSummary\n\n### match: audit\n- source.md\n', encoding='utf-8')
        (self.root / 'source.md').write_text('PRIVATE_FIXTURE_BODY', encoding='utf-8')
        (self.root / 'app.py').write_text('VALUE=1\n')
        self.exchange = Exchange(self.root)
        self.task = self.exchange.enqueue('audit', 'read context', ['app.py'], ['verify'])

    def tearDown(self):
        self.temp.cleanup()

    def read(self):
        plan = self.exchange.context_plan(self.task['id'])
        source = plan['sources'][0]
        return self.exchange.context_read(self.task['id'], source['path'], source['sha256'], plan['brief_sha256'])

    def test_history_survives_acceptance_without_loading_current_sources(self):
        read = self.read()
        claimed = self.exchange.claim(self.task['id'], 'fixture')
        self.exchange.submit(self.task['id'], claimed['claim'], 'done')
        self.exchange.review(self.task['id'], 'accepted', 'verified fixture')
        (self.root / 'source.md').unlink()
        (self.root / 'PROJECT_CONTEXT.md').unlink()
        audit = self.exchange.context_history(self.task['id'])
        self.assertEqual(audit['loaded'][0]['id'], read['read_id'])
        self.assertEqual(audit['loaded_total'], 1)
        self.assertNotIn('PRIVATE_FIXTURE_BODY', json.dumps(audit))
        with self.assertRaises(ConnectorError):
            self.exchange.context_plan(self.task['id'])

    def test_limit_order_and_task_isolation(self):
        ids = [self.read()['read_id'] for _ in range(22)]
        audit = self.exchange.context_history(self.task['id'])
        self.assertEqual(audit['loaded_total'], 22)
        self.assertEqual(audit['loaded_limit'], 20)
        self.assertEqual([r['id'] for r in audit['loaded']], list(reversed(ids))[:20])
        other = self.exchange.enqueue('other', 'unrelated', ['app.py'], ['verify'])
        self.assertEqual(self.exchange.context_history(other['id'])['loaded'], [])
        with self.assertRaises(ConnectorError):
            self.exchange.context_history('unknown')

    def test_http_query_origin_and_read_only_behavior(self):
        server = create_ui_server(self.exchange, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}/api/workbench/context-audit'
        try:
            self.read()
            with urlopen(base + '?task_id=' + self.task['id'], timeout=5) as response:
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                result = json.load(response)
            self.assertEqual(result['loaded_total'], 1)
            self.assertNotIn('PRIVATE_FIXTURE_BODY', json.dumps(result))
            for query in ['', '?task_id=', '?task_id=missing', '?task_id=x&task_id=y', '?task_id=x&limit=5', '?x']:
                with self.subTest(query=query), self.assertRaises(HTTPError) as error:
                    urlopen(base + query, timeout=5)
                self.assertEqual(error.exception.code, 400)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base + '?task_id=' + self.task['id'], headers={'Origin': 'https://example.invalid'}), timeout=5)
            self.assertEqual(error.exception.code, 403)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(base, data=b'{}', headers={'Content-Type': 'application/json'}), timeout=5)
            self.assertEqual(error.exception.code, 404)
            self.assertEqual(self.exchange.context_history(self.task['id'])['loaded_total'], 1)
            self.assertEqual(self.exchange.get(self.task['id'])['state'], 'queued')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
