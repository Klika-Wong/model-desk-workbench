"""Tests for usage_import.py -- offline, temp-directory, no network.

Fixtures reproduce the *actual* OpenCode CLI event shape: `type`, `timestamp`,
`sessionID` and `part` are top-level; `part.tokens` carries the counters; there
is no `payload` wrapper and no `part.modelID`.  The model is supplied by the
caller (`import_events(..., model)` / CLI `--model`) and is never inferred.

Every test runs in a real temporary directory that stands in for the project,
so path guards exercise real files and CLI round-trips are meaningful.
"""
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from heatmap import aggregate
import usage_import

# 2025-12-05T06:04:00.123Z (UTC)
STAMP = 1764914640123
MODEL = 'explicit/model'


def step(session='ses_1', part='prt_1', tokens=None, stamp=STAMP, ptype='step_finish'):
    return {'type': ptype,
            'timestamp': stamp,
            'sessionID': session,
            'part': {'id': part,
                     'tokens': {'input': 10, 'output': 5, 'reasoning': 3,
                                'cache': {'read': 7, 'write': 2}} if tokens is None else tokens}}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.project = os.path.join(self.dir, 'project')
        os.mkdir(self.project)

    def tearDown(self):
        self._tmp.cleanup()

    def path(self, name):
        return os.path.join(self.dir, name)

    def write_jsonl(self, rows, name='events.jsonl'):
        path = self.path(name)
        with open(path, 'w', encoding='utf-8') as fh:
            for row in rows:
                fh.write((row if isinstance(row, str) else json.dumps(row)) + '\n')
        return path

    def read_jsonl(self, path):
        with open(path, encoding='utf-8') as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                usage_import.main(list(argv))
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()


class ImportTests(Base):
    def test_exactly_four_separate_actual_events(self):
        events = usage_import.import_events([step()], self.project, MODEL)
        self.assertEqual(len(events), 4)
        self.assertEqual({e['metric']: e['value'] for e in events},
                         {'input_tokens': 10, 'output_tokens': 5,
                          'reasoning_tokens': 3, 'cache_read_tokens': 7})
        for event in events:
            self.assertEqual(set(event), usage_import.FIELDS)
            self.assertEqual(event['source'], 'opencode-cli-step-finish')
            self.assertEqual(event['agent'], 'opencode')
            self.assertEqual(event['quality'], 'actual')
            self.assertEqual(event['model'], MODEL)
            self.assertEqual(event['project'], self.project)
            self.assertEqual(event['timestamp'], '2025-12-05T06:04:00.123Z')

    def test_reasoning_and_cache_not_merged_into_output_or_input(self):
        events = usage_import.import_events([step()], self.project, MODEL)
        by = {e['metric']: e['value'] for e in events}
        self.assertNotEqual(by['output_tokens'], 5 + 3)
        self.assertNotEqual(by['input_tokens'], 10 + 7)
        self.assertEqual(len({e['id'] for e in events}), 4)

    def test_zero_is_actual_zero_and_missing_is_unknown(self):
        events = usage_import.import_events(
            [step(tokens={'input': 0, 'output': 4, 'cache': {}})], self.project, MODEL)
        by = {e['metric']: e for e in events}
        self.assertEqual((by['input_tokens']['value'], by['input_tokens']['quality']), (0, 'actual'))
        self.assertEqual((by['reasoning_tokens']['value'], by['reasoning_tokens']['quality']), (None, 'unknown'))
        self.assertEqual((by['cache_read_tokens']['value'], by['cache_read_tokens']['quality']), (None, 'unknown'))
        self.assertEqual(by['output_tokens']['value'], 4)

    def test_duplicates_dedup_and_identical_events_are_one(self):
        events = usage_import.import_events([step(), step()], self.project, MODEL)
        self.assertEqual(len(events), 4)

    def test_conflicting_duplicate_refused(self):
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.import_events([step(), step(tokens={'input': 11, 'output': 5,
                                                             'reasoning': 3,
                                                             'cache': {'read': 7}})],
                                       self.project, MODEL)
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.import_events([step(), step(stamp=STAMP + 1)], self.project, MODEL)

    def test_only_step_finish_and_no_content_echo(self):
        secret = 'TOPSECRET-CONVERSATION-BODY'
        rows = [{'type': 'text', 'timestamp': STAMP, 'sessionID': 'ses_1',
                 'part': {'type': 'text', 'text': secret}},
                {'type': 'tool', 'timestamp': STAMP, 'sessionID': 'ses_1',
                 'part': {'callID': 'c1', 'state': {'input': secret, 'output': secret}}},
                {'type': 'reasoning', 'timestamp': STAMP, 'sessionID': 'ses_1',
                 'part': {'text': secret}},
                step()]
        events = usage_import.import_events(rows, self.project, MODEL)
        self.assertEqual(len(events), 4)
        self.assertNotIn(secret, json.dumps(events))

    def test_ignores_unknown_extra_fields_silently(self):
        event = step()
        event['part']['text'] = 'not echoed'
        event['part']['modelID'] = 'must/not/be/inferred'
        event['meta'] = {'provider': 'x'}
        events = usage_import.import_events([event], self.project, MODEL)
        self.assertNotIn('not echoed', json.dumps(events))
        # No modelID and no payload wrapper: the caller's model wins verbatim.
        self.assertEqual({e['model'] for e in events}, {MODEL})

    def test_payload_wrapper_legacy_shape_rejected(self):
        legacy = {'type': 'step_finish',
                  'payload': {'sessionID': 'ses_1', 'timestamp': STAMP,
                              'part': {'id': 'prt_1', 'modelID': MODEL,
                                       'tokens': {'input': 1}}}}
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.import_events([legacy], self.project, MODEL)

    def test_invalid_metrics_rejected(self):
        for bad in (True, -1, 1.5, '3', None):
            with self.assertRaises(usage_import.UsageImportError):
                usage_import.import_events([step(tokens={'input': bad})], self.project, MODEL)
        for bad in (float('nan'), float('inf')):
            with self.assertRaises(usage_import.UsageImportError):
                usage_import.import_events([step(tokens={'output': bad})], self.project, MODEL)
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.import_events([step(tokens={'input': 1.0})], self.project, MODEL)

    def test_bad_timestamp_and_identity_rejected(self):
        for stamp in ('1764914640123', None, True, -1, 1e40, 1.5, float('nan'), 0, -1000):
            with self.assertRaises(usage_import.UsageImportError):
                usage_import.import_events([step(stamp=stamp)], self.project, MODEL)
        for bad in ('not-an-object', [], 5):
            with self.assertRaises(usage_import.UsageImportError):
                usage_import.import_events([bad], self.project, MODEL)
        good = step()
        broken = []
        for field in ('part', 'timestamp', 'sessionID'):
            clone = json.loads(json.dumps(good))
            clone.pop(field)
            broken.append(clone)
        for part_change in ({'tokens': []}, {'id': ''}, {'id': 'p\n'}, {'id': 5}):
            clone = json.loads(json.dumps(good))
            clone['part'].update(part_change)
            broken.append(clone)
        no_tokens = json.loads(json.dumps(good))
        no_tokens['part'].pop('tokens')
        broken.append(no_tokens)
        bad_session = json.loads(json.dumps(good))
        bad_session['sessionID'] = ''
        broken.append(bad_session)
        bad_part_type = json.loads(json.dumps(good))
        bad_part_type['part'] = []
        broken.append(bad_part_type)
        for record in broken:
            with self.assertRaises(usage_import.UsageImportError, msg=sorted(record)):
                usage_import.import_events([record], self.project, MODEL)

    def test_model_must_be_explicit_and_sane(self):
        for bad in ('', '   ', None, 5, 'bad\nmodel', 'x' * 201):
            with self.assertRaises(usage_import.UsageImportError):
                usage_import.import_events([step()], self.project, bad)

    def test_ids_stable_from_source_session_part_metric(self):
        first = usage_import.import_events([step()], self.project, MODEL)
        second = usage_import.import_events([step()], self.project, MODEL)
        self.assertEqual([e['id'] for e in first], [e['id'] for e in second])
        other = usage_import.import_events([step(part='prt_2')], self.project, MODEL)
        self.assertEqual(set(e['id'] for e in first) & set(e['id'] for e in other), set())
        for event in first:
            self.assertTrue(event['id'].strip())

    def test_project_must_be_explicit_absolute_existing_directory(self):
        missing = self.path('nope')
        for bad in ('', '   ', 'relative/path', missing, self.path('events.jsonl')):
            with self.assertRaises(usage_import.UsageImportError):
                usage_import.import_events([step()], bad, MODEL)
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.import_events([step()], None, MODEL)

    def test_model_desk_project_refused(self):
        bad = os.path.join(self.project, '.model-desk')
        os.mkdir(bad)
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.import_events([step()], bad, MODEL)


class CompatTests(Base):
    def test_output_consumed_by_heatmap_with_utc_buckets(self):
        events = usage_import.convert(self.write_jsonl([step()]), self.project, MODEL)
        report = aggregate(events, self.project)
        cells = report['cells']
        # Four metrics; the 06:04Z sample falls in local hour 14 (UTC+8).
        self.assertEqual(len(cells), 4)
        metrics = {c['metric']: c for c in cells}
        self.assertEqual(set(metrics), {'input_tokens', 'output_tokens',
                                        'reasoning_tokens', 'cache_read_tokens'})
        self.assertEqual(metrics['input_tokens']['value'], 10)
        self.assertEqual(metrics['cache_read_tokens']['value'], 7)
        self.assertEqual(metrics['output_tokens']['hour'], 14)
        self.assertEqual(metrics['output_tokens']['date'], '2025-12-05')
        self.assertEqual(metrics['output_tokens']['quality'], 'actual')
        self.assertEqual(metrics['output_tokens']['model'], MODEL)
        self.assertNotIn('duration_ms', metrics)

    def test_unknown_quality_reaches_aggregate(self):
        events = usage_import.convert(self.write_jsonl([step(tokens={'input': 2})]),
                                      self.project, MODEL)
        cells = aggregate(events, self.project)['cells']
        unknown = [c for c in cells if c['quality'] == 'unknown']
        self.assertEqual(len(unknown), 3)
        self.assertTrue(all(c['value'] is None for c in unknown))
        self.assertEqual(len(cells), 4)

    def test_output_is_metadata_only(self):
        secret = 'PRIVATE-MESSAGE-TEXT'
        path = self.write_jsonl([{'type': 'text', 'timestamp': STAMP, 'sessionID': 's',
                                  'part': {'text': secret}}, step()])
        events = usage_import.convert(path, self.project, MODEL)
        blob = json.dumps(events)
        self.assertNotIn(secret, blob)
        for event in events:
            self.assertEqual(set(event), usage_import.FIELDS)


class FileTests(Base):
    def test_malformed_jsonl_reports_line_without_content(self):
        secret = 'LEAKED-BODY-CONTENT'
        source = self.write_jsonl([json.dumps(step()), '{"type": "%s" broken' % secret, secret])
        out_path = self.path('usage.jsonl')
        code, out, err = self.run_cli('--input', source, '--project', self.project,
                                      '--model', MODEL, '--output', out_path)
        self.assertEqual(code, 2)
        self.assertNotIn(secret, out + err)
        self.assertNotIn('usage_import.py', err)
        self.assertTrue(os.path.isfile(source))  # the real fixture stays put
        self.assertFalse(os.path.lexists(out_path))  # no partial output written

    def test_invalid_utf8_rejected_without_content(self):
        path = self.path('events.jsonl')
        with open(path, 'wb') as fh:
            fh.write(b'\xff\xfe\x00bad')
        with self.assertRaises(usage_import.UsageImportError):
            usage_import.read_events(path)

    def test_bounded_input_over_10_mib(self):
        path = self.path('big.jsonl')
        with open(path, 'wb') as fh:
            fh.truncate(usage_import.MAX_BYTES + 1)
        out_path = self.path('usage.jsonl')
        code, _, err = self.run_cli('--input', path, '--project', self.project,
                                    '--model', MODEL, '--output', out_path)
        self.assertEqual(code, 2)
        self.assertNotIn('null', err)
        self.assertFalse(os.path.lexists(out_path))

    def test_same_input_output_refused(self):
        path = self.write_jsonl([step()])
        with open(path, encoding='utf-8') as fh:
            before = fh.read()
        code, _, _ = self.run_cli('--input', path, '--project', self.project,
                                  '--model', MODEL, '--output', path)
        self.assertEqual(code, 2)
        alias = os.path.join(self.dir, 'sub', '..', 'events.jsonl')
        code, _, _ = self.run_cli('--input', path, '--project', self.project,
                                  '--model', MODEL, '--output', alias)
        self.assertEqual(code, 2)
        with open(path, encoding='utf-8') as fh:
            self.assertEqual(fh.read(), before)

    def test_protected_input_names_refused(self):
        for name in ('credentials.json', 'credentials', 'auth.json', '.env', 'id_rsa.key',
                     'tokens', 'x.pem'):
            path = self.path(name)
            # Denied names are rejected before existence or content is checked.
            # Do not create credential-like targets even as disposable fixtures.
            with self.assertRaises(usage_import.UsageImportError):
                usage_import._guard(path)
            out_path = self.path('usage-' + name + '.jsonl')
            code, out, err = self.run_cli('--input', path, '--project', self.project,
                                          '--model', MODEL, '--output', out_path)
            self.assertEqual(code, 2, name)
            self.assertNotIn('input_tokens', out + err)
            self.assertFalse(os.path.lexists(out_path) and os.path.getsize(out_path), name)

    def test_model_desk_output_refused(self):
        desk = os.path.join(self.dir, '.model-desk')
        os.mkdir(desk)
        path = self.write_jsonl([step()])
        code, _, _ = self.run_cli('--input', path, '--project', self.project,
                                  '--model', MODEL, '--output', os.path.join(desk, 'usage.jsonl'))
        self.assertEqual(code, 2)
        self.assertEqual(os.listdir(desk), [])


class CliTests(Base):
    def test_round_trip_jsonl_output(self):
        path = self.write_jsonl([step(), step(part='prt_2'), {'type': 'text'}])
        out_path = self.path('usage-events.jsonl')
        code, out, err = self.run_cli('--input', path, '--project', self.project,
                                      '--model', MODEL, '--output', out_path)
        self.assertEqual((code, err), (0, ''))
        rows = self.read_jsonl(out_path)
        self.assertEqual(len(rows), 8)  # one event per line, not one wrapper object
        for row in rows:
            self.assertEqual(set(row), usage_import.FIELDS)
        self.assertEqual({r['model'] for r in rows}, {MODEL})
        # heatmap.py consumes the JSONL directly (same file the .ps1 produces).
        cells = aggregate(rows, self.project)['cells']
        self.assertEqual({c['metric']: c['value'] for c in cells}['input_tokens'], 20)

    def test_cli_round_trip_matches_heatmap_cli(self):
        """True end-to-end: usage_import.py -> file -> heatmap.py --input."""
        import heatmap
        path = self.write_jsonl([step()])
        out_path = self.path('usage-events.jsonl')
        report_path = self.path('report.json')
        code, _, _ = self.run_cli('--input', path, '--project', self.project,
                                  '--model', MODEL, '--output', out_path)
        self.assertEqual(code, 0)
        argv = sys.argv
        sys.argv = ['heatmap.py', '--input', out_path, '--project', self.project,
                    '--output', report_path]
        try:
            heatmap.main()
        finally:
            sys.argv = argv
        with open(report_path, encoding='utf-8') as fh:
            report = json.load(fh)
        self.assertEqual(len(report['cells']), 4)
        self.assertEqual(report['project'], self.project)

    def test_stdout_jsonl_when_no_output(self):
        path = self.write_jsonl([step()])

        class Capture:
            def __init__(self):
                self.buffer = self
                self.bytes = bytearray()

            def write(self, data):
                self.bytes.extend(data)
                return len(data)

            def flush(self):
                pass

        sink, real_stdout = Capture(), sys.stdout
        sys.stdout = sink
        try:
            usage_import.main(['--input', path, '--project', self.project, '--model', MODEL])
        finally:
            sys.stdout = real_stdout
        rows = [json.loads(line) for line in sink.bytes.decode('utf-8').splitlines() if line.strip()]
        self.assertEqual(len(rows), 4)  # independent JSONL events, no wrapper object
        for row in rows:
            self.assertEqual(set(row), usage_import.FIELDS)
            self.assertEqual(row['model'], MODEL)

    def test_model_argument_is_required(self):
        path = self.write_jsonl([step()])
        code, out, err = self.run_cli('--input', path, '--project', self.project,
                                      '--output', self.path('usage-events.jsonl'))
        self.assertEqual(code, 2)
        self.assertIn('--model', err)
        self.assertNotIn('input_tokens', out)

    def test_relative_project_refused_by_cli(self):
        path = self.write_jsonl([step()])
        code, _, err = self.run_cli('--input', path, '--project', 'relative',
                                    '--model', MODEL, '--output', self.path('usage-events.jsonl'))
        self.assertEqual(code, 2)
        self.assertNotIn('Traceback', err)

    def test_bom_and_blank_lines_tolerated(self):
        path = self.path('bom.jsonl')
        with open(path, 'w', encoding='utf-8-sig') as fh:
            fh.write('\n' + json.dumps(step()) + '\n\n')
        self.assertEqual(len(usage_import.convert(path, self.project, MODEL)), 4)


if __name__ == '__main__':
    unittest.main()
