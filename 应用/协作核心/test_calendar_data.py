import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from calendar_data import calendar_data


def cell(hour, value=10, observations=1, quality='actual', date='2026-11-27', **kw):
    return dict({'date': date, 'hour': hour, 'agent': 'codex', 'model': 'sol', 'metric': 'output_tokens',
                 'quality': quality, 'value': value, 'observations': observations}, **kw)


class CalendarDataTests(unittest.TestCase):
    def call(self, cells, **kw):
        args = dict(agent='codex', model='sol', metric='output_tokens', quality='actual',
                    start='2026-11-26', end='2026-11-28')
        args.update(kw)
        return calendar_data({'schema': 1, 'project': 'fixture', 'cells': cells}, **args)

    def test_days_missing_and_filtered_hours(self):
        cells = [cell(5), cell(2, value=7, observations=2), cell(2, date='2026-11-29'),
                 cell(3, quality='estimated'), cell(4, metric='input_tokens'),
                 cell(6, model='other'), cell(7, agent='other')]
        data = self.call(cells)
        self.assertEqual([d['date'] for d in data['days']], ['2026-11-26', '2026-11-27', '2026-11-28'])
        empty, day, last = data['days']
        self.assertEqual((empty['value'], empty['observations'], empty['hours']), (None, 0, []))
        self.assertEqual([h['hour'] for h in day['hours']], [2, 5])
        self.assertEqual((day['value'], day['observations']), (17, 3))
        self.assertEqual((last['value'], last['observations']), (None, 0))
        self.assertEqual((data['project'], data['metric'], data['quality']), ('fixture', 'output_tokens', 'actual'))

    def test_unknown_and_zero(self):
        cells = [cell(1, value=0, observations=3), cell(2, value=None, quality='unknown')]
        day = self.call(cells)['days'][1]
        self.assertEqual((day['value'], day['observations']), (0, 3))
        day = self.call(cells, quality='unknown')['days'][1]
        self.assertEqual((day['value'], day['observations']), (None, 1))

    def test_day_mixing_known_and_unknown_is_null(self):
        with self.assertRaises(ValueError):
            calendar_data({'schema': 1, 'project': 'p', 'cells': [cell(1), cell(2, value=None)]},
                          'codex', 'sol', 'output_tokens', 'actual', '2026-11-27', '2026-11-27')

    def test_rejects_bad_requests(self):
        for args in ({'start': '2026-1-01'}, {'end': '2028-01-01'}, {'start': '2026-02-30'},
                     {'metric': 'remaining_quota'}, {'quality': 'prompt'}, {'start': '2026-11-29'}):
            with self.assertRaises(ValueError):
                self.call([], **args)
        with self.assertRaises(ValueError):
            self.call([], start='2020-01-01', end='2021-01-02')
        self.assertEqual(len(self.call([], start='2024-01-01', end='2024-12-31')['days']), 366)

    def test_rejects_bad_cells_and_duplicates(self):
        for changed in ({'value': True}, {'value': -1}, {'value': float('nan')},
                        {'value': float('inf')}, {'value': 1.5}, {'value': '10'},
                        {'hour': 24}, {'hour': -1}, {'observations': 0}, {'observations': 1.5},
                        {'observations': True}, {'quality': 'prompt'}, {'quality': ['actual']},
                        {'agent': ''}, {'agent': 7}, {'model': None}, {'model': ' '},
                        {'metric': 'remaining_quota'}, {'metric': 'output token'}, {'metric': None},
                        {'date': '2026-11-27T00:00'}, {'extra': 1}):
            with self.assertRaises(ValueError):
                self.call([dict(cell(1), **changed)])
        with self.assertRaises(ValueError):
            self.call([cell(3), cell(3, value=1)])

    def test_counter_integers_and_duration_may_float(self):
        def run(metric, value):
            return calendar_data({'schema': 1, 'project': 'p', 'cells': [cell(1, metric=metric, value=value)]},
                                 'codex', 'sol', metric, 'actual', '2026-11-27', '2026-11-27')['days'][0]['value']

        for metric in ('input_tokens', 'output_tokens', 'reasoning_tokens', 'cache_read_tokens', 'requests'):
            with self.assertRaises(ValueError):
                run(metric, 2.0)
            with self.assertRaises(ValueError):
                run(metric, 1.5)
            self.assertEqual(run(metric, 0), 0)
            self.assertEqual(run(metric, 10 ** 6 + 1), 10 ** 6 + 1)
        for value in (12.5, 0, 1.25e3):
            self.assertEqual(run('duration_ms', value), value)
        for value in (-0.5, float('nan'), float('inf'), '1'):
            with self.assertRaises(ValueError):
                run('duration_ms', value)

    def test_unknown_requires_null_and_never_sums(self):
        for value in (0, 5, 1.5, False):
            with self.assertRaises(ValueError):
                self.call([cell(1, quality='unknown', value=value)])
            with self.assertRaises(ValueError):
                self.call([cell(1, quality='estimated', value=None)])
        # Malformed cell outside the requested group is still rejected.
        with self.assertRaises(ValueError):
            self.call([cell(1), cell(2, quality='unknown', value=42, agent='other')])
        # Unknown hours never contribute to a numeric total.
        cells = [cell(1, value=None, quality='unknown'), cell(2, value=None, quality='unknown')]
        day = self.call(cells, quality='unknown')['days'][1]
        self.assertEqual((day['value'], day['observations']), (None, 2))

    def test_rejects_bad_report_shape(self):
        with self.assertRaises(ValueError):
            calendar_data({'schema': 2, 'project': 'p', 'cells': []}, 'a', 'b', 'requests', 'actual',
                          '2026-11-27', '2026-11-27')
        with self.assertRaises(ValueError):
            calendar_data({'schema': 1, 'project': 'p'}, 'a', 'b', 'requests', 'actual', '2026-11-27', '2026-11-27')
        with self.assertRaises(ValueError):
            calendar_data({'schema': 1, 'project': '', 'cells': []}, 'a', 'b', 'requests', 'actual',
                          '2026-11-27', '2026-11-27')
        with self.assertRaises(ValueError):
            calendar_data({'schema': 1, 'project': 'p', 'cells': ['x']}, 'a', 'b', 'requests', 'actual',
                          '2026-11-27', '2026-11-27')
        with self.assertRaises(ValueError):
            calendar_data({'schema': 1, 'project': 'p', 'cells': []}, 'a', '', 'requests', 'actual',
                          '2026-11-27', '2026-11-27')

    def test_no_mutation_and_hours_are_copies(self):
        cells = [cell(4), cell(2, value=None, quality='unknown')]
        report = {'schema': 1, 'project': 'fixture', 'cells': cells}
        before = json.dumps(report, sort_keys=True)
        data = self.call(cells)
        self.assertEqual(json.dumps(report, sort_keys=True), before)
        self.assertEqual(data['days'][1]['hours'], [cell(4)])
        calendar_data(report, 'codex', 'sol', 'output_tokens', 'unknown', '2026-11-27', '2026-11-27')
        self.assertEqual(json.dumps(report, sort_keys=True), before)
        data['days'][1]['hours'].clear()
        self.assertEqual(json.dumps(report, sort_keys=True), before)
        self.assertEqual(len(self.call(cells)['days'][1]['hours']), 1)
        first, second = self.call(cells), self.call(cells)
        first['days'][1]['hours'][0]['value'] = 99
        self.assertEqual(second['days'][1]['hours'][0]['value'], 10)
        self.assertIsNone(cells[1]['value'])

    def test_cli_roundtrip_and_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, 'report.json'), Path(folder, 'calendar.json')
            source.write_text(json.dumps({'schema': 1, 'project': 'fixture', 'cells': [cell(9, value=3)]}),
                              encoding='utf-8')
            cmd = [sys.executable, 'calendar_data.py', '--input', str(source), '--agent', 'codex',
                   '--model', 'sol', '--metric', 'output_tokens', '--quality', 'actual',
                   '--start', '2026-11-27', '--end', '2026-11-27']
            done = subprocess.run(cmd + ['--output', str(target)], capture_output=True, text=True,
                                  cwd=Path(__file__).parent)
            self.assertEqual(done.returncode, 0, done.stderr)
            data = json.loads(target.read_text(encoding='utf-8'))
            self.assertEqual(data['days'][0]['value'], 3)
            same = subprocess.run(cmd + ['--output', str(source)], capture_output=True, text=True,
                                  cwd=Path(__file__).parent)
            self.assertEqual(same.returncode, 2)
            self.assertNotIn('fixture', same.stdout + same.stderr)
            bad = subprocess.run(cmd[:-1] + ['2026-11-26', '--output', str(target)],
                                 capture_output=True, text=True, cwd=Path(__file__).parent)
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(json.loads(source.read_text(encoding='utf-8'))['project'], 'fixture')


if __name__ == '__main__':
    unittest.main()
