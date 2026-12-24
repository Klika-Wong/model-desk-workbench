"""Controller-owned semantic checks, separate from executor self-tests."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

from call_ledger import CallLedger
from ledger_calendar import build_calendar
from project_connector import Exchange
from workbench_ui import create_ui_server


def call(identifier='c1', *, origin=None, version='v1', account='local', source='fixture', value=0, quality='actual'):
    metadata = dict(task_id='t', phase='review', attempt=1, agent='fixture', model='exact-model',
                    usage_profile='fixture-v1', version=version, account_alias=account)
    if origin is not None:
        metadata['record_origin'] = origin
    return dict(id=identifier, metadata=metadata, recorded_at='2026-11-28T17:00:00+00:00',
                result=dict(outcome='completed', duration_ms=5, cost=None, provider_request_count=None, observations=[dict(id=identifier + ':o1',
                    source=source, metric='output_tokens', value=value, quality=quality)]), review=None)


class LedgerCalendarAcceptance(unittest.TestCase):
    def build(self, calls):
        return build_calendar(dict(schema=1, project='fixture-project', calls=calls, granularity='client_invocation', coverage='fixture'), '2026-11-28', '2026-11-30')

    def test_time_unknown_zero_and_input_integrity(self):
        a = call(value=0)
        b = call('c2', source='other', value=None, quality='unknown')
        original = copy.deepcopy([a, b])
        data = self.build([a, b])
        self.assertEqual([a, b], original)
        self.assertEqual(data['days'][0]['hours'], [])
        hours = data['days'][1]['hours']
        self.assertEqual({h['hour'] for h in hours}, {1})
        self.assertEqual({(h['quality'], h['value']) for h in hours}, {('actual', 0), ('unknown', None)})
        self.assertEqual(len({h['agent'] for h in hours}), 2)
        self.assertIsNone(data['days'][1]['value'])

    def test_import_timestamp_never_used_and_unknown_identity_not_merged(self):
        calls = [call('old', origin='historical_import'), call('controller', origin='controller_task_import'),
                 call('a', version=None), call('b', version=None)]
        pending = call('pending')
        pending['result'] = None
        data = self.build(calls + [pending])
        hours = data['days'][1]['hours']
        self.assertEqual(len(hours), 2)
        self.assertEqual(len({h['agent'] for h in hours}), 2)
        self.assertEqual(sum(data['excluded_counts'].values()), 3)

    def test_duplicate_conflict_and_body_exclusion(self):
        item = call(value=7)
        item['result']['observations'].append(copy.deepcopy(item['result']['observations'][0]))
        item['metadata']['private_body'] = 'DO_NOT_FORWARD_THIS_BODY'
        data = self.build([item])
        self.assertEqual(len(data['days'][1]['hours']), 1)
        self.assertNotIn('DO_NOT_FORWARD_THIS_BODY', json.dumps(data))
        item['result']['observations'][1]['value'] = 8
        with self.assertRaises(ValueError):
            self.build([item])

    def test_hours_and_observations_are_not_collapsed(self):
        a, b = call('morning', value=2), call('noon', value=3)
        b['recorded_at'] = '2026-11-28T20:00:00+00:00'
        data = self.build([a, b])
        self.assertEqual(len(data['groups']), 1)
        self.assertEqual([(h['hour'], h['value']) for h in data['days'][1]['hours']], [(1, 2), (4, 3)])
        self.assertIsNone(data['days'][1]['value'])
        duplicate = copy.deepcopy(b)
        duplicate['id'] = 'third'
        same = self.build([a, b, duplicate])
        self.assertEqual(len(same['days'][1]['hours']), 2)
        duplicate['result']['observations'][0]['value'] = 8
        with self.assertRaises(ValueError):
            self.build([a, b, duplicate])

    def test_real_http_ledger_snapshot_and_parameter_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / '工作台新界面').mkdir()
            ledger = CallLedger(root)
            item = call()
            ledger.begin(item['id'], item['metadata'])
            ledger.finish(item['id'], 'completed', 5, item['result']['observations'])
            with ledger.exchange.connect() as db:
                db.execute('UPDATE call_records SET recorded_at=? WHERE id=?', (item['recorded_at'], item['id']))
            server = create_ui_server(Exchange(root), port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}/api/workbench/calendar'
            try:
                with urlopen(base + '?start=2026-11-28&end=2026-11-30', timeout=5) as response:
                    data = json.load(response)
                self.assertEqual(data['project'], str(root))
                self.assertEqual(data['days'][1]['hours'][0]['value'], 0)
                for query in ['', '?start=2026-11-01', '?start=x&end=y', '?start=2026-11-01&end=2026-11-30&other=1', '?start=2026-11-01&start=2026-11-01&end=2026-11-30']:
                    with self.subTest(query=query), self.assertRaises(HTTPError) as error:
                        urlopen(base + query, timeout=5)
                    self.assertEqual(error.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
