"""Isolated unit tests for ledger_calendar.build_calendar (no ledger DB, no network)."""
import copy
import json
import unittest

from ledger_calendar import build_calendar


def obs(obs_id, metric='output_tokens', value=10, quality='actual', source='fixture'):
    return dict(id=obs_id, metric=metric, value=value, quality=quality, source=source)


def call(call_id, *, recorded_at='2026-11-27T02:15:00+00:00', observations=None,
         outcome='completed', **metadata):
    meta = dict(task_id='t', phase='implement', attempt=1, agent='fixture', model='fixture-model',
                usage_profile='native-v1', version='v1', account_alias='acct-a')
    meta.update(metadata)
    for key in [k for k, v in meta.items() if v is None]:
        meta.pop(key)
    if observations is None:
        observations = [obs(call_id + ':out')]
    return dict(id=call_id, metadata=meta, recorded_at=recorded_at,
                result=dict(outcome=outcome, duration_ms=123, cost=None,
                            provider_request_count=None, observations=observations),
                review=None)


def export(*calls, project='C:/fixture'):
    return dict(schema=1, project=project, granularity='client_invocation',
                coverage='instrumented entries only; no full-host coverage claim',
                calls=list(calls))


class CalendarBuildTests(unittest.TestCase):
    def build(self, *calls, start='2026-11-27', end='2026-11-29'):
        return build_calendar(export(*calls), start, end)

    def test_shape_and_empty_days(self):
        data = self.build()
        self.assertEqual(data['schema'], 1)
        self.assertEqual(data['project'], 'C:/fixture')
        self.assertEqual((data['start'], data['end']), ('2026-11-27', '2026-11-29'))
        self.assertEqual([d['date'] for d in data['days']],
                         ['2026-11-27', '2026-11-28', '2026-11-29'])
        for day in data['days']:
            self.assertEqual((day['value'], day['observations'], day['hours']), (None, [], []))
        self.assertEqual(data['groups'], [])
        self.assertIn('excluded_counts', data)
        self.assertIn('note', data)
        self.assertNotIn('total', json.dumps(data))

    def test_utc_plus_8_bucketing_across_midnight(self):
        # 23:30Z = 07:30 +08 the next day; 15:59Z = 23:59 +08 same day.
        data = self.build(call('a', recorded_at='2026-11-26T23:30:00Z'),
                          call('b', recorded_at='2026-11-27T15:59:00+00:00'))
        day_a, day_b = data['days'][0], data['days'][1]
        self.assertEqual([h['hour'] for h in day_a['hours']], [7, 23])
        self.assertEqual(day_b['hours'], [])
        self.assertEqual((day_a['value'], day_b['value']), (None, None))
        # 16:00Z = 00:00 +08 two days later; a naive timestamp is refused.
        for stamp in ('2026-11-27T16:00:00', 'not-a-time'):
            with self.assertRaises(ValueError):
                self.build(call('c', recorded_at=stamp))

    def test_actual_zero_and_unknown_stay_distinct(self):
        zero = call('z', observations=[obs('z:o', value=0)])
        unk = call('u', observations=[obs('u:o', value=None, quality='unknown', source='other')])
        data = self.build(zero, unk)
        hours = data['days'][0]['hours']
        self.assertEqual([(h['quality'], h['value']) for h in hours],
                         [('actual', 0), ('unknown', None)])
        self.assertIsNone(data['days'][0]['value'])
        zero_only = self.build(zero)['days'][0]
        self.assertIsNone(zero_only['value'])
        self.assertEqual(zero_only['hours'][0]['value'], 0)
        unknown_only = self.build(unk)['days'][0]
        self.assertIsNone(unknown_only['value'])
        self.assertEqual(len(unknown_only['hours'][0]['observations']), 1)
        self.assertEqual(unknown_only['observations'], [])

    def test_two_sources_same_metric_not_merged(self):
        data = self.build(call('a', observations=[obs('a:o', value=5, source='src-1')]),
                          call('b', observations=[obs('b:o', value=7, source='src-2')]))
        hours = data['days'][0]['hours']
        self.assertEqual(len(hours), 2)
        self.assertEqual(sorted(h['value'] for h in hours), [5, 7])
        agents = {h['agent'] for h in hours}
        self.assertEqual(len(agents), 2)
        self.assertEqual(len(data['groups']), 2)
        self.assertEqual({g['source'] for g in data['groups']}, {'src-1', 'src-2'})

    def test_metrics_and_qualities_never_summed(self):
        entries = [obs('a:i', metric='input_tokens', value=3),
                   obs('a:o', metric='output_tokens', value=4),
                   obs('a:e', metric='output_tokens', value=5, quality='estimated')]
        day = self.build(call('a', observations=entries))['days'][0]
        self.assertEqual(len(day['hours']), 3)
        self.assertIsNone(day['value'])

    def test_version_profile_account_isolation(self):
        base = dict(recorded_at='2026-11-27T01:00:00+00:00')
        data = self.build(
            call('a', **base),
            call('b', **base),
            call('c', **base, version='v2'),
            call('d', **base, usage_profile='native-v2'),
            call('e', **base, account_alias='acct-b'),
            call('f', **base, model='other-model'))
        self.assertEqual(len(data['groups']), 5)
        self.assertEqual(len({g['agent'] for g in data['groups']}), 5)
        self.assertEqual(len({g['group_key'] for g in data['groups']}), 5)
        self.assertEqual(len(data['days'][0]['hours']), 6)
        models = {g['model'] for g in data['groups']}
        self.assertIn('fixture-model', models)
        self.assertIn('other-model', models)

    def test_missing_identity_isolated_per_call(self):
        base = dict(recorded_at='2026-11-27T01:00:00+00:00')
        data = self.build(call('a', **base, version=None),
                          call('b', **base, version=None),
                          call('c', **base, account_alias=None),
                          call('d', **base))
        self.assertEqual(len(data['groups']), 4)
        self.assertEqual(len({g['agent'] for g in data['groups']}), 4)
        self.assertEqual(sum(g['group_key'].startswith('call/') for g in data['groups']), 3)
        self.assertTrue(any(group['version'] is None for group in data['groups']))
        self.assertTrue(any(group['account_alias'] is None for group in data['groups']))
        self.assertTrue(any('version未知' in group['agent'] for group in data['groups']))
        self.assertTrue(any('account未知' in group['agent'] for group in data['groups']))

    def test_imported_and_in_progress_excluded(self):
        imported = call('h', record_origin='historical_import')
        controller = call('c', record_origin='controller_task_import')
        explicit = call('i', record_origin='instrumented')
        data = self.build(imported, controller, explicit)
        self.assertEqual(data['excluded_counts']['origin_not_instrumented'], 2)
        self.assertEqual(len(data['days'][0]['hours']), 1)
        self.assertEqual(data['days'][0]['hours'][0]['value'],
                         explicit['result']['observations'][0]['value'])
        pending = call('p')
        pending['result'] = None
        self.assertEqual(self.build(imported, pending)['excluded_counts']['in_progress'], 1)

    def test_range_bounds_and_limits(self):
        far = call('x', recorded_at='2025-01-01T00:00:00+00:00')
        data = self.build(far)
        self.assertEqual(data['excluded_counts']['outside_range'], 1)
        self.assertEqual(data['days'][0]['hours'], [])
        for start, end in (('2026-1-01', '2026-11-29'), ('2026-02-30', '2026-03-01'),
                           ('2026-11-29', '2026-11-27'), ('2024-01-01', '2025-01-02'),
                           ('2026-11-27', '2026-11-27T00:00')):
            with self.assertRaises(ValueError):
                build_calendar(export(), start, end)
        self.assertEqual(len(build_calendar(export(), '2026-01-01', '2026-12-31')['days']), 365)
        self.assertEqual(len(build_calendar(export(), '2024-01-01', '2024-12-31')['days']), 366)
        many = [call('c%d' % i) for i in range(10001)]
        with self.assertRaises(ValueError):
            build_calendar(export(*many), '2026-11-27', '2026-11-27')

    def test_duplicates_deduped_and_conflicts_rejected(self):
        dup = call('a', observations=[obs('a:o'), obs('a:o')])
        data = self.build(dup)
        hours = data['days'][0]['hours']
        self.assertEqual(len(hours), 1)
        self.assertEqual(hours[0]['value'], 10)
        self.assertEqual(len(hours[0]['observations']), 1)
        for conflict in ([obs('a:o'), obs('a:o', value=11)],
                         [obs('a:o'), obs('a:o', quality='estimated')],
                         [obs('a:o', value=-1)], [obs('a:o', value=True)],
                         [obs('a:o', value=1.5)], [obs('a:o', value=None, quality='actual')],
                         [obs('a:o', value=3, quality='unknown')],
                         [obs('a:o', metric='remaining_quota')], [obs('a:o', quality='prompt')],
                         [dict(obs('a:o'), extra='x')]):
            with self.assertRaises(ValueError):
                self.build(call('a', observations=conflict))
        with self.assertRaises(ValueError):
            self.build(call('same'), call('same'))
        with self.assertRaises(ValueError):
            self.build(call('same'), call('same', version='v2'))

    def test_errors_do_not_echo_records(self):
        secret = 'PRIVATE_PROMPT_FIXTURE'
        bad = call('a')
        bad['metadata']['prompt'] = secret
        self.assertNotIn(secret, json.dumps(self.build(bad)))
        bad_obs = call('b', observations=[obs('b:o', value=-5, source=secret)])
        with self.assertRaises(ValueError) as raised:
            self.build(bad_obs)
        self.assertNotIn(secret, str(raised.exception))
        for broken in (dict(call('c'), recorded_at='2026-11-27T01:00:00'),
                       call('d', outcome='cancelled'),
                       call('e', agent=' '), call('f', model=None),
                       {'id': 'g', 'metadata': {}, 'recorded_at': '2026-11-27T01:00:00+00:00',
                        'result': None, 'review': None},
                       ({'nope': 1})):
            with self.assertRaises(ValueError) as raised:
                self.build(broken)
            self.assertNotIn(secret, str(raised.exception))
        for bad_export in (dict(export(), schema=2), dict(export(), extra=1),
                           {'schema': 1, 'project': 'p', 'calls': []},
                           dict(export(), project='')):
            with self.assertRaises(ValueError):
                build_calendar(bad_export, '2026-11-27', '2026-11-27')

    def test_no_body_passthrough_and_input_unchanged(self):
        secret = 'PRIVATE_RESPONSE_BODY'
        record = call('a', observations=[obs('a:o')], task_kind='review', executor='x')
        record['metadata']['prompt_digest'] = 'a' * 64
        record['metadata']['note'] = secret
        record['result']['text'] = secret
        record['result']['observations'][0]['raw'] = secret
        # Extra keys anywhere make the record/schema invalid rather than leak.
        with self.assertRaises(ValueError):
            self.build(record)
        record['result'].pop('text')
        record['metadata'].pop('note')
        record['result']['observations'][0].pop('raw')
        data = self.build(record)
        text = json.dumps(data, ensure_ascii=False)
        self.assertNotIn(secret, text)
        self.assertNotIn('prompt_digest', text)
        self.assertNotIn('duration_ms', text)
        self.assertNotIn('executor', text)
        hour = data['days'][0]['hours'][0]
        self.assertEqual(set(hour), {'hour', 'agent', 'model', 'metric', 'quality', 'value',
                                     'observations'})
        self.assertEqual(set(hour['observations'][0]), {'source', 'detail'})
        self.assertIn('call a', hour['observations'][0]['detail'])
        self.assertIn('a:o', hour['observations'][0]['detail'])
        for group in data['groups']:
            self.assertTrue({'group_key', 'agent', 'model', 'usage_profile', 'version',
                             'account_alias', 'source'} <= set(group))
        self.assertIn('不是全宿主计量', data['note'])

    def test_pure_function_and_fresh_outputs(self):
        record = call('a', observations=[obs('a:o'), obs('a:i', metric='input_tokens', value=4)])
        source = export(record)
        before = copy.deepcopy(source)
        first = build_calendar(source, '2026-11-27', '2026-11-29')
        self.assertEqual(source, before)
        first['days'][0]['hours'].clear()
        first['days'][0]['observations'].clear()
        first['groups'].clear()
        second = build_calendar(source, '2026-11-27', '2026-11-29')
        self.assertEqual(len(second['days'][0]['hours']), 2)
        self.assertEqual(len(second['groups']), 1)
        self.assertEqual(source, before)
        third = build_calendar(source, '2026-11-27', '2026-11-29')
        self.assertEqual(second, third)


if __name__ == '__main__':
    unittest.main()
