"""Offline tests for quota_report.py -- temp fixtures only, no network."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import quota_report
from quota_timeline import timeline


def snapshot(**changes):
    base = dict(id='a', timestamp='2026-11-28T10:00:00Z', provider='fixture',
                account_scope='local-alias', bucket='codex', window_minutes=300,
                resets_at='2026-11-28T15:00:00Z', used_percent=10, source='fixture')
    base.update(changes)
    return base


class RenderTests(unittest.TestCase):
    def test_fields_and_delta_rendered(self):
        report = timeline([snapshot(), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=23)])
        page = quota_report.render_quota(report)
        for text in ('2026-11-28T10:00:00Z', '2026-11-28T11:00:00Z', 'fixture', 'local-alias',
                     'codex', '>300<', '23% / 77%', '2026-11-28T15:00:00Z', 'comparable',
                     '>13<', '>—<'):
            self.assertIn(text, page)
        self.assertNotIn('<!doctype', page.lower())
        self.assertNotIn('<body', page.lower())

    def test_unknown_values(self):
        page = quota_report.render_quota(timeline([snapshot(used_percent=None)]))
        self.assertIn('未知', page)
        self.assertIn('>unknown<', page)
        page = quota_report.render_quota(timeline([snapshot(resets_at=None)]))
        self.assertEqual(page.count('未知'), 1)

    def test_html_escaping(self):
        evil = '<script>alert("x")</script>'
        row = dict(snapshot(id='a', provider=evil, bucket="b'&"), remaining_percent=90,
                   comparison='initial', delta_percentage_points=None)
        report = {'schema': 1, 'note': evil, 'snapshots': [row]}
        page = quota_report.render_quota(report)
        self.assertNotIn('<script>', page)
        self.assertIn('&lt;script&gt;', page)
        self.assertIn('b&#x27;&amp;', page)

    def test_empty_report(self):
        page = quota_report.render_quota({'schema': 1, 'snapshots': [], 'note': 'n'})
        self.assertIn('无快照', page)

    def test_invalid_schema_and_percent(self):
        good = dict(snapshot(remaining_percent=90, comparison='initial', delta_percentage_points=None))
        for report in ({'schema': 2, 'snapshots': [good], 'note': ''},
                       {'schema': 1, 'snapshots': [good]},
                       {'schema': 1, 'snapshots': [dict(good, used_percent=101, remaining_percent=-1)], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, used_percent=float('nan'))], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, remaining_percent=40)], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, provider='  ')], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, comparison='weird')], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, delta_percentage_points=float('inf'))], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, window_minutes=True)], 'note': ''},
                       {'schema': 1, 'snapshots': [good], 'note': None},
                       {'schema': 1, 'snapshots': [dict(good, timestamp='2026-11-28T10:00:00')], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, resets_at='not-a-time')], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, comparison=None)], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, comparison=['comparable'])], 'note': ''},
                       {'schema': 1, 'snapshots': [dict(good, used_percent=None, remaining_percent=None,
                                                        comparison='comparable', delta_percentage_points=5)],
                        'note': ''}):
            with self.assertRaises(ValueError):
                quota_report.render_quota(report)

        # Realistic timeline() output for every status must render or reject
        # consistently: only same-cycle comparable rows carry a delta.
        cases = [
            [snapshot()],
            [snapshot(used_percent=None)],
            [snapshot(used_percent=None), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=30)],
            [snapshot(), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=30)],
            [snapshot(), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=None)],
            [snapshot(resets_at=None), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=30)],
            [snapshot(), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=30,
                                  resets_at='2026-11-28T16:00:00Z')],
            [snapshot(used_percent=40), snapshot(id='b', timestamp='2026-11-28T11:00:00Z', used_percent=30)],
            [snapshot(), snapshot(id='b', used_percent=30)],
        ]
        seen = set()
        for snaps in cases:
            report = timeline(snaps)
            seen.update(row['comparison'] for row in report['snapshots'])
            page = quota_report.render_quota(report)
            self.assertIn('<section class="quota-report">', page)
        self.assertEqual(seen, {'initial', 'unknown', 'comparable', 'previous_unknown',
                                'cycle_unknown', 'cycle_changed', 'counter_decreased',
                                'ambiguous_same_time'})

    def test_delta_matches_timeline_output(self):
        # Only 'comparable' carries a delta; every other status keeps it null,
        # and 'unknown' requires an unknown used percentage.
        good = dict(snapshot(remaining_percent=90, comparison='comparable', delta_percentage_points=3))
        self.assertIn('>3<', quota_report.render_quota({'schema': 1, 'snapshots': [good], 'note': ''}))
        for bad in (dict(good, comparison='cycle_unknown'),
                    dict(good, comparison='cycle_changed'),
                    dict(good, comparison='previous_unknown'),
                    dict(good, comparison='counter_decreased'),
                    dict(good, comparison='ambiguous_same_time'),
                    dict(good, comparison='initial'),
                    dict(good, delta_percentage_points=101),
                    dict(good, delta_percentage_points=-1),
                    dict(good, delta_percentage_points=True),
                    dict(good, delta_percentage_points=float('nan'))):
            with self.assertRaises(ValueError):
                quota_report.render_quota({'schema': 1, 'snapshots': [bad], 'note': ''})
        # 'unknown' used percent with a null delta is legitimate timeline output.
        page = quota_report.render_quota({'schema': 1, 'note': '', 'snapshots': [
            dict(good, comparison='unknown', used_percent=None, remaining_percent=None,
                 delta_percentage_points=None)]})
        self.assertIn('>unknown<', page)
        for bad in (dict(good, comparison='unknown'),
                    dict(good, used_percent=None, remaining_percent=None,
                         delta_percentage_points=None),
                    dict(good, used_percent=None, remaining_percent=None)):
            with self.assertRaises(ValueError):
                quota_report.render_quota({'schema': 1, 'snapshots': [bad], 'note': ''})
        total = quota_report.render_quota({'schema': 1, 'note': '', 'snapshots': [
            dict(good, used_percent=50, remaining_percent=50, delta_percentage_points=100)]})
        self.assertIn('>100<', total)


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def path(self, name):
        return os.path.join(self.dir, name)

    def run_cli(self, *argv):
        return subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'quota_report.py'), *argv],
                              capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))

    def write(self, payload, name='report.json'):
        path = self.path(name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(payload if isinstance(payload, str) else json.dumps(payload))
        return path

    def test_roundtrip(self):
        source = self.write(timeline([snapshot(used_percent=42)]))
        target = self.path('out.html')
        done = self.run_cli('--input', source, '--output', target)
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(target, encoding='utf-8') as handle:
            self.assertIn('42% / 58%', handle.read())

    def test_reject_bad_input(self):
        source = self.write('{"schema": 1, "snapshots": [1], "note": ""}')
        done = self.run_cli('--input', source, '--output', self.path('out.html'))
        self.assertEqual(done.returncode, 2)
        self.assertIn('raw contents are not displayed', done.stderr)
        self.assertNotIn('snapshots', done.stderr)
        self.assertFalse(os.path.exists(self.path('out.html')))

    def test_reject_input_as_output_and_protected(self):
        source = self.write(timeline([snapshot()]))
        self.assertEqual(self.run_cli('--input', source, '--output', source).returncode, 2)
        for bad in ('/refused/.env', '/refused/credentials', '/refused/.hidden',
                    '/refused/key.pem', '/refused/token.bak', '/refused/auth.json'):
            # Lexical refusals only: these targets are never created on disk.
            done = self.run_cli('--input', source, '--output', bad)
            self.assertEqual(done.returncode, 2)
            self.assertIn('raw contents are not displayed', done.stderr)
        for guarded in ('/refused/.model-desk/report.json',):
            done = self.run_cli('--input', guarded, '--output', self.path('out.html'))
            self.assertEqual(done.returncode, 2)
            done = self.run_cli('--input', source, '--output', '/refused/.model-desk/x.html')
            self.assertEqual(done.returncode, 2)
        self.assertFalse(os.path.exists(self.path('out.html')))

    def test_refuse_target_is_lexical(self):
        for path in ('/a/.env', '/a/.env.local', 'credentials', 'x/credentials/y.html',
                     '/a/token.json', '/a/key.pem', '/a/sub/.hidden.html', '', '  ',
                     '/a/.model-desk/x.html'):
            with self.assertRaises(ValueError):
                quota_report._refuse_target(path)
        for path in ('out.html', 'sub/report-2026.json', 'authx.html', 'coookies.html'):
            self.assertEqual(quota_report._refuse_target(path), path)

    def test_invalid_metadata_cli_no_raw_contents(self):
        row = dict(snapshot(remaining_percent=90, comparison='cycle_unknown',
                            delta_percentage_points=4))
        source = self.write({'schema': 1, 'note': '', 'snapshots': [row]})
        target = self.path('out.html')
        done = self.run_cli('--input', source, '--output', target)
        self.assertEqual(done.returncode, 2)
        self.assertIn('raw contents are not displayed', done.stderr)
        self.assertNotIn('cycle_unknown', done.stderr)
        self.assertNotIn(str(source), done.stderr)
        self.assertFalse(os.path.exists(target))
        for payload in ('not json', '[1, 2]', '{"schema": 1, "snapshots": {}, "note": ""}'):
            source = self.write(payload)
            done = self.run_cli('--input', source, '--output', self.path('out2.html'))
            self.assertEqual(done.returncode, 2)
            self.assertIn('raw contents are not displayed', done.stderr)
            self.assertNotIn('not json', done.stderr)
            self.assertFalse(os.path.exists(self.path('out2.html')))


if __name__ == '__main__':
    unittest.main()
