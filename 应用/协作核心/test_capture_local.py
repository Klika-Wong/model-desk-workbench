import hashlib
import io
import json
import re
import tempfile
import unittest
from unittest.mock import patch

from pathlib import Path

from call_ledger import CallLedger
from capture_local import _opener, run_local

DIGEST = 'a' * 64
PROMPT_FIXTURE = 'PRIVATE_PROMPT_FIXTURE'
REPLY_FIXTURE = 'PRIVATE_REPLY_FIXTURE'
SIZE_LIMIT = 2 * 1024 * 1024


def reply_obj(done=True, response=REPLY_FIXTURE, **extra):
    body = {'model': 'fixture:7b', 'response': response, 'done': done}
    body.update(extra)
    return body


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _exact(raw, size):
    """Pad *raw* to exactly *size* bytes with trailing JSON whitespace."""
    return raw + b' ' * (size - len(raw))


class FakeOpener:
    """Stand-in for ``build_opener(...)``; never touches a socket."""

    def __init__(self, tags, generate, tags_size=None, generate_size=None):
        self.tags = tags
        self.generate = generate
        self.tags_size = tags_size
        self.generate_size = generate_size
        self.calls = []

    def _at(self, value, size):
        if isinstance(value, BaseException):
            raise value
        if callable(value):
            value = value()
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode('utf-8')
        if size is not None:
            raw = _exact(raw, size)
        return Response(raw)

    def open(self, request, timeout=None):
        self.calls.append((request.get_method(), request.full_url))
        if request.get_method() == 'GET':
            return self._at(self.tags, self.tags_size)
        return self._at(self.generate, self.generate_size)


class LocalCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.task = self.root / 'task.txt'
        self.task.write_text(PROMPT_FIXTURE, encoding='utf-8')
        self.ledger = CallLedger(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def run_with(self, opener, model='fixture:7b', **kwargs):
        with patch('capture_local._opener', return_value=opener):
            return run_local(str(self.root), model, self.task, **kwargs)

    def tags(self, name='fixture:7b', digest=DIGEST):
        return {'models': [{'name': name, 'digest': digest, 'model': 'fixture'}]}

    def test_exact_model_and_adapter_overrides_forged_identity(self):
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=7, eval_count=11))
        forged = dict(task_id='task-1', phase='implement', attempt=2, version='forged',
                      executor='forged', usage_profile='forged-profile',
                      model='forged', prompt_digest='c' * 64)
        result = self.run_with(opener, call_metadata=forged)
        row = self.ledger.get(result['call_id'])
        meta = row['metadata']
        self.assertEqual(meta['model'], 'fixture:7b')
        self.assertEqual(meta['version'], DIGEST)
        self.assertEqual(meta['executor'], 'ollama-native')
        self.assertEqual(meta['usage_profile'], 'ollama-generate-v1')
        self.assertEqual(meta['prompt_digest'], hashlib.sha256(PROMPT_FIXTURE.encode()).hexdigest())
        self.assertEqual((meta['task_id'], meta['phase'], meta['attempt']), ('task-1', 'implement', 2))
        self.assertEqual([c[0] for c in opener.calls], ['GET', 'POST'])
        self.assertTrue(all(url.startswith('http://127.0.0.1:11434/') for _, url in opener.calls))

    def test_defaults_when_call_metadata_absent(self):
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=2))
        result = self.run_with(opener)
        meta = self.ledger.get(result['call_id'])['metadata']
        self.assertEqual(meta['task_id'], result['call_id'])
        self.assertEqual((meta['phase'], meta['attempt']), ('unknown', 1))

    def test_exact_name_required_no_fallback_and_no_download(self):
        opener = FakeOpener(self.tags('fixture:7b-q4'), reply_obj())
        with self.assertRaises(ValueError):
            self.run_with(opener)
        self.assertEqual([c[0] for c in opener.calls], ['GET'])
        self.assertEqual(self.ledger.export()['calls'], [])

    def test_empty_digest_rejected_before_generate(self):
        for digest in ('', None, 'not a digest!'):
            opener = FakeOpener({'models': [{'name': 'fixture:7b', 'digest': digest}]}, reply_obj())
            with self.assertRaises(ValueError):
                self.run_with(opener)
            self.assertEqual([c[0] for c in opener.calls], ['GET'])

    def test_generate_request_shape(self):
        captured = {}

        def generate():
            return reply_obj(prompt_eval_count=0, eval_count=0)

        opener = FakeOpener(self.tags(), generate)
        original = opener.open

        def open_(request, timeout=None):
            if request.get_method() == 'POST':
                captured['body'] = json.loads(request.data.decode('utf-8'))
            return original(request, timeout=timeout)

        opener.open = open_
        self.run_with(opener, num_ctx=2048, num_predict=64)
        self.assertEqual(captured['body']['stream'], False)
        self.assertEqual(captured['body']['model'], 'fixture:7b')
        self.assertEqual(captured['body']['prompt'], PROMPT_FIXTURE)
        self.assertEqual(captured['body']['options'],
                         {'temperature': 0, 'num_ctx': 2048, 'num_predict': 64})

    def test_counters_actual_zero_and_unknown(self):
        cases = [
            (dict(prompt_eval_count=13, eval_count=29), (13, 29)),
            (dict(prompt_eval_count=0, eval_count=0), (0, 0)),
            ({'prompt_eval_count': 4}, (4, None)),
            ({'eval_count': 3}, (None, 3)),
            ({}, (None, None)),
        ]
        for extra, expected in cases:
            opener = FakeOpener(self.tags(), reply_obj(**extra))
            result = self.run_with(opener)
            obs = {o['metric']: o for o in self.ledger.get(result['call_id'])['result']['observations']}
            self.assertEqual((obs['input_tokens']['value'], obs['output_tokens']['value']), expected)
            for metric in ('input_tokens', 'output_tokens'):
                value = obs[metric]['value']
                self.assertEqual(obs[metric]['quality'], 'unknown' if value is None else 'actual')
            self.assertNotIn('reasoning_tokens', obs)
            self.assertNotIn('cache_read_tokens', obs)
            self.assertNotIn('total_tokens', obs)

    def test_completed_records_duration_and_no_review(self):
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=1))
        result = self.run_with(opener)
        row = self.ledger.get(result['call_id'])
        self.assertTrue(result['execution_completed'])
        self.assertEqual(row['result']['outcome'], 'completed')
        self.assertIsInstance(row['result']['duration_ms'], int)
        self.assertGreaterEqual(row['result']['duration_ms'], 0)
        self.assertIsNone(row['review'])
        self.assertIsNone(row['result']['cost'])
        self.assertIsNone(row['result']['provider_request_count'])

    def test_response_files_never_enter_ledger_or_output(self):
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=1))
        result = self.run_with(opener)
        self.assertEqual(result['response'], REPLY_FIXTURE)
        for text in (json.dumps(self.ledger.export(), ensure_ascii=False),
                     json.dumps(result['response'] and self.ledger.get(result['call_id']), ensure_ascii=False)):
            self.assertNotIn(REPLY_FIXTURE, text)
            self.assertNotIn(PROMPT_FIXTURE, text)

    def test_cli_prints_only_identity_and_status(self):
        import runpy
        import sys
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=1))
        out = io.StringIO()
        argv = ['capture_local.py', '--project', str(self.root), '--model', 'fixture:7b',
                '--task-file', str(self.task)]
        import capture_local
        with patch('urllib.request.build_opener', return_value=opener), \
             patch.object(sys, 'argv', argv), \
             patch.object(sys, 'stdout', out):
            runpy.run_path(capture_local.__file__, run_name='__main__')
        payload = json.loads(out.getvalue())
        self.assertEqual(set(payload), {'call_id', 'execution_completed'})
        self.assertTrue(re.fullmatch(r'[0-9a-f]{32}', payload['call_id']))
        self.assertTrue(payload['execution_completed'])
        self.assertNotIn(REPLY_FIXTURE, out.getvalue())
        self.assertNotIn(PROMPT_FIXTURE, out.getvalue())
        self.assertEqual(self.ledger.get(payload['call_id'])['result']['outcome'], 'completed')

    def test_cli_failure_exits_without_body(self):
        import runpy
        import sys
        import capture_local
        opener = FakeOpener(self.tags(), reply_obj(done=False))
        err, out = io.StringIO(), io.StringIO()
        argv = ['capture_local.py', '--project', str(self.root), '--model', 'fixture:7b',
                '--task-file', str(self.task)]
        with patch('urllib.request.build_opener', return_value=opener), \
             patch.object(sys, 'argv', argv), \
             patch.object(sys, 'stderr', err), \
             patch.object(sys, 'stdout', out):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_path(capture_local.__file__, run_name='__main__')
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(out.getvalue(), '')
        self.assertNotIn(REPLY_FIXTURE, err.getvalue())

    def test_post_transport_failure_leaves_failed_record_without_retry(self):
        for failure in (OSError('fixture'), ConnectionResetError('fixture')):
            opener = FakeOpener(self.tags(), failure)
            with self.assertRaises(ValueError):
                self.run_with(opener)
            self.assertEqual([c[0] for c in opener.calls], ['GET', 'POST'])
        calls = self.ledger.export()['calls']
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call['result']['outcome'], 'failed')
            self.assertEqual(self.ledger_sources(call), {'ollama-generate-v1'})

    def ledger_sources(self, call):
        return {o['source'] for o in call['result']['observations']}

    def test_invalid_generate_payloads_are_refused(self):
        bad = [
            b'not json',
            [],
            {'done': False, 'response': REPLY_FIXTURE},
            reply_obj(done=False),
            reply_obj(error='fixture error'),
            reply_obj(response=None),
            reply_obj(response=123),
            reply_obj(prompt_eval_count=True),
            reply_obj(prompt_eval_count=-1),
            reply_obj(eval_count=1.5),
            reply_obj(eval_count='3'),
        ]
        for payload in bad:
            opener = FakeOpener(self.tags(), payload)
            with self.assertRaises(ValueError):
                self.run_with(opener)
        calls = self.ledger.export()['calls']
        self.assertEqual(len(calls), len(bad))
        for call in calls:
            self.assertEqual(call['result']['outcome'], 'failed')
            self.assertNotIn(REPLY_FIXTURE, json.dumps(call))

    def test_interrupt_marks_interrupted(self):
        opener = FakeOpener(self.tags(), KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self.run_with(opener)
        calls = self.ledger.export()['calls']
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['result']['outcome'], 'interrupted')
        self.assertEqual([c[0] for c in opener.calls], ['GET', 'POST'])

    def test_response_size_boundary(self):
        body = json.dumps(reply_obj(prompt_eval_count=1, eval_count=1)).encode('utf-8')
        self.run_with(FakeOpener(self.tags(), body, generate_size=SIZE_LIMIT))
        with self.assertRaises(ValueError):
            self.run_with(FakeOpener(self.tags(), body, generate_size=SIZE_LIMIT + 1))
        outcomes = [c['result']['outcome'] for c in self.ledger.export()['calls']]
        self.assertCountEqual(outcomes, ['completed', 'failed'])

    def test_catalog_size_boundary_and_invalid_catalog(self):
        tags = {'models': [{'name': 'fixture:7b', 'digest': DIGEST}]}
        self.run_with(FakeOpener(tags, reply_obj(prompt_eval_count=1, eval_count=1),
                                 tags_size=SIZE_LIMIT))
        with self.assertRaises(ValueError):
            self.run_with(FakeOpener(tags, reply_obj(), tags_size=SIZE_LIMIT + 1))
        rejected = FakeOpener({'models': {}}, reply_obj())
        with self.assertRaises(ValueError):
            self.run_with(rejected)
        conflict = FakeOpener({'models': [{'name': 'a', 'digest': DIGEST},
                                          {'name': 'a', 'digest': 'c' * 64}]}, reply_obj())
        with self.assertRaises(ValueError):
            self.run_with(conflict)
        offline = FakeOpener(OSError('fixture'), reply_obj())
        with self.assertRaises(ValueError):
            self.run_with(offline)
        for opener in (rejected, conflict, offline):
            self.assertEqual([c[0] for c in opener.calls], ['GET'])
        outcomes = [c['result']['outcome'] for c in self.ledger.export()['calls']]
        self.assertEqual(outcomes, ['completed'])
        self.assertEqual(len(self.ledger.export()['calls']), 1)

    def test_parameter_validation_and_no_network(self):
        for name, value in (('num_ctx', True), ('num_ctx', 0), ('num_ctx', 131073),
                            ('num_ctx', 1.0), ('num_ctx', '4096'),
                            ('num_predict', False), ('num_predict', -1),
                            ('num_predict', 8193), ('num_predict', None)):
            opener = FakeOpener(self.tags(), reply_obj())
            with self.assertRaises(ValueError):
                self.run_with(opener, **{name: value})
            self.assertEqual(opener.calls, [])
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=1))
        self.run_with(opener, num_ctx=131072, num_predict=8192)
        self.assertEqual([c[0] for c in opener.calls], ['GET', 'POST'])

    def test_task_bounds_and_path_guard(self):
        self.task.write_bytes(b'x' * 32769)
        opener = FakeOpener(self.tags(), reply_obj())
        with self.assertRaises(ValueError):
            self.run_with(opener)
        self.assertEqual(opener.calls, [])
        self.task.write_bytes(b'x' * 32768)
        opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=1))
        self.run_with(opener)
        self.assertEqual([c[0] for c in opener.calls], ['GET', 'POST'])
        forbidden = self.root / '.env'
        forbidden.write_text('x')
        with patch('capture_local._opener', return_value=FakeOpener(self.tags(), reply_obj())) as used:
            with self.assertRaises(ValueError):
                run_local(str(self.root), 'fixture:7b', forbidden)
            with self.assertRaises(ValueError):
                run_local(str(self.root / '.model-desk'), 'fixture:7b', self.task)
            used.assert_not_called()

    def test_adapter_metadata_schema_refusals(self):
        # Body-like or unknown fields must be refused by the ledger, not stored.
        for extra in ({'prompt': 'fixture'}, {'response': 'fixture'}, {'unknown_field': 'x'}):
            opener = FakeOpener(self.tags(), reply_obj(prompt_eval_count=1, eval_count=1))
            with self.assertRaises(ValueError):
                self.run_with(opener, call_metadata=extra)
            self.assertEqual([c[0] for c in opener.calls], ['GET'])
        self.assertEqual(self.ledger.export()['calls'], [])

    def test_opener_ignores_environment_proxies(self):
        with patch('capture_local.build_opener') as build:
            _opener()
        self.assertEqual(build.call_args.args[0].proxies, {})

    def test_configuration_hash_null_counts_and_model_mismatch(self):
        good = self.run_with(FakeOpener(self.tags(), reply_obj(prompt_eval_count=None, eval_count=0)),
                             call_metadata={'configuration_digest':'forged','prompt_digest':'forged'})
        record = self.ledger.get(good['call_id'])
        self.assertRegex(record['metadata']['configuration_digest'], r'^[0-9a-f]{64}$')
        counts = {o['metric']: o['value'] for o in record['result']['observations']}
        self.assertIsNone(counts['input_tokens'])
        self.assertEqual(counts['output_tokens'], 0)
        bad = reply_obj()
        bad['model'] = 'another:7b'
        with self.assertRaises(ValueError):
            self.run_with(FakeOpener(self.tags(), bad))


if __name__ == '__main__':
    unittest.main()
