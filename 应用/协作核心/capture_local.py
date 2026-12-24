"""Run one explicitly requested local Ollama generation, retain metadata only.

No retries, no model substitution, no silent cancellation. The prompt comes
from an explicit task file; the response is returned to the caller for
independent acceptance and is never stored in the ledger or printed by the
CLI. Only the fixed loopback endpoint is used, with environment proxies and
credentials ignored. Generation counters are native observations, not a
universal token total; a model listing is not a generation call.
"""
import argparse
import hashlib
import http.client
import json
import re
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import (
    HTTPRedirectHandler, ProxyHandler, Request, build_opener)

from call_ledger import CallLedger
from usage_import import (
    UsageImportError, _identifier, require_input, require_project)

BASE_URL = 'http://127.0.0.1:11434'
TAGS_PATH = '/api/tags'
GENERATE_PATH = '/api/generate'
EXECUTOR = 'ollama-native'
USAGE_PROFILE = 'ollama-generate-v1'
MODEL_SOURCE = 'ollama/version'


class _NoRedirect(HTTPRedirectHandler):
    """Redirects are not followed; an off-host Location is never contacted."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener():
    return build_opener(ProxyHandler({}), _NoRedirect())


def _positive(value, name, ceiling):
    if isinstance(value, bool) or not isinstance(value, int):
        raise UsageImportError('%s must be an integer' % name)
    if not 1 <= value <= ceiling:
        raise UsageImportError('%s must be a positive integer <= %d' % (name, ceiling))
    return value


def _digest(name):
    _identifier(name, 'model')
    return hashlib.sha256(name.encode('utf-8')).hexdigest()


def _catalog(opener):
    try:
        with opener.open(Request(BASE_URL + TAGS_PATH, method='GET'), timeout=30) as reply:
            raw = reply.read(2 * 1024 * 1024 + 1)
    except (OSError, http.client.HTTPException):
        raise UsageImportError('local model catalog is unavailable') from None
    if len(raw) > 2 * 1024 * 1024:
        raise UsageImportError('model catalog exceeds bounded capture')
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError, UnicodeDecodeError):
        raise UsageImportError('model catalog is not valid JSON') from None
    models = data.get('models') if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise UsageImportError('model catalog list required')
    catalog = {}
    for item in models:
        if not isinstance(item, dict):
            raise UsageImportError('model catalog entry must be an object')
        name, digest = item.get('name'), item.get('digest')
        if not isinstance(name, str):
            raise UsageImportError('catalog model name must be a string')
        name = name.strip()
        if not name or len(name) > 200 or any(not ch.isprintable() for ch in name):
            raise UsageImportError('catalog model name is not a usable identifier')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9A-Za-z:_-]{1,128}', digest):
            raise UsageImportError('catalog digest is missing or malformed')
        if catalog.setdefault(name, digest) != digest:
            raise UsageImportError('conflicting catalog digest for one name')
    return catalog


def _count(reply, name):
    if name not in reply or reply[name] is None:
        return None
    value = reply[name]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise UsageImportError('%s must be a nonnegative integer' % name)
    return value


def _generate(opener, model, prompt, num_ctx, num_predict):
    request_data = dict(model=model, prompt=prompt, stream=False,
                        options=dict(temperature=0, num_ctx=num_ctx,
                                     num_predict=num_predict))
    if model == 'ds7b-fast:latest':
        request_data['think'] = False
    body = json.dumps(request_data,
                      ensure_ascii=False).encode('utf-8')
    request = Request(BASE_URL + GENERATE_PATH, data=body, method='POST',
                      headers={'Content-Type': 'application/json'})
    try:
        with opener.open(request, timeout=600) as reply:
            raw = reply.read(2 * 1024 * 1024 + 1)
    except HTTPError as error:
        try:
            error.close()
        except Exception:
            pass
        raise UsageImportError('local generation request was refused') from None
    except (OSError, http.client.HTTPException):
        raise UsageImportError('local generation transport failed') from None
    if len(raw) > 2 * 1024 * 1024:
        raise UsageImportError('generation response exceeds bounded capture')
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError, UnicodeDecodeError):
        raise UsageImportError('generation response is not valid JSON') from None
    if not isinstance(data, dict):
        raise UsageImportError('generation response must be an object')
    if data.get('error'):
        raise UsageImportError('generation reported an error')
    if data.get('done') is not True:
        raise UsageImportError('generation did not complete')
    if data.get('model', model) != model:
        raise UsageImportError('returned model does not match requested model')
    response = data.get('response')
    if not isinstance(response, str):
        raise UsageImportError('generation response text required')
    return data, response


def _observation(call_id, metric, value):
    return dict(id='%s:%s' % (call_id, metric), metric=metric, value=value,
                quality='unknown' if value is None else 'actual', source=USAGE_PROFILE)


def run_local(project, model, task_file, *, num_ctx=4096, num_predict=512,
              call_metadata=None):
    project = require_project(project)
    model = _identifier(model, 'model')
    num_ctx = _positive(num_ctx, 'num_ctx', 131072)
    num_predict = _positive(num_predict, 'num_predict', 8192)
    if call_metadata is not None and not isinstance(call_metadata, dict):
        raise UsageImportError('call metadata must be an object')
    task_file = Path(require_input(task_file)).resolve(strict=True)
    if task_file.stat().st_size > 32768:
        raise UsageImportError('task exceeds 32 KiB')
    with task_file.open('rb') as source:
        prompt_bytes = source.read(32769)
    if len(prompt_bytes) > 32768:
        raise UsageImportError('task exceeds 32 KiB')
    prompt = prompt_bytes.decode('utf-8-sig')
    opener = _opener()
    catalog = _catalog(opener)
    if model not in catalog:
        raise UsageImportError('model is not present in the local catalog; nothing downloaded')
    digest = catalog[model]

    call_id = uuid.uuid4().hex
    metadata = dict(call_metadata or {})
    # Adapter-controlled identity: caller metadata cannot forge these.
    metadata.update(dict(agent=EXECUTOR, model=model, version=digest, executor=EXECUTOR,
                         usage_profile=USAGE_PROFILE,
                         thinking='disabled' if model == 'ds7b-fast:latest' else 'model_default',
                         configuration_digest=hashlib.sha256(json.dumps(dict(temperature=0,
                             think=False if model == 'ds7b-fast:latest' else None,
                             num_ctx=num_ctx, num_predict=num_predict),sort_keys=True,
                             separators=(',', ':')).encode('utf-8')).hexdigest(),
                         prompt_digest=hashlib.sha256(prompt.encode('utf-8')).hexdigest()))
    metadata.setdefault('task_id', call_id)
    metadata.setdefault('phase', 'unknown')
    metadata.setdefault('attempt', 1)

    ledger = CallLedger(project)
    ledger.begin(call_id, metadata)
    started = time.monotonic()
    try:
        reply, response = _generate(opener, model, prompt, num_ctx, num_predict)
        response = re.sub(r'<think>.*?</think>', '', response, flags=re.DOTALL).strip()
        if not response or '<think>' in response or '</think>' in response:
            raise UsageImportError('generation produced no final response')
        # Counters are read before any finish so a malformed reply leaves a record.
        input_tokens = _count(reply, 'prompt_eval_count')
        output_tokens = _count(reply, 'eval_count')
    except BaseException as error:
        interrupted = isinstance(error, (KeyboardInterrupt, SystemExit))
        ledger.finish(call_id,
                      'interrupted' if interrupted else 'failed',
                      round((time.monotonic() - started) * 1000),
                      [_observation(call_id, 'requests', None)])
        raise
    duration = round((time.monotonic() - started) * 1000)
    ledger.finish(call_id, 'completed', duration, [
        _observation(call_id, 'input_tokens', input_tokens),
        _observation(call_id, 'output_tokens', output_tokens),
        _observation(call_id, 'requests', None)])
    return {'call_id': call_id, 'response': response, 'execution_completed': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project', 'model', 'task-file'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--num-ctx', type=int, default=4096)
    parser.add_argument('--num-predict', type=int, default=512)
    parser.add_argument('--metadata-file', help='Optional bounded JSON metadata for task/attempt/control linkage')
    args = parser.parse_args()
    try:
        metadata = None
        if args.metadata_file:
            path = Path(require_input(args.metadata_file))
            if path.stat().st_size > 16384:
                raise UsageImportError('metadata exceeds bound')
            metadata = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(metadata, dict):
                raise UsageImportError('metadata object required')
        result = run_local(args.project, args.model, args.task_file,
                           num_ctx=args.num_ctx, num_predict=args.num_predict,
                           call_metadata=metadata)
        print(json.dumps({'call_id': result['call_id'],
                          'execution_completed': result['execution_completed']}))
    except (ValueError, OSError):
        parser.exit(2, 'Capture failed; response text is never displayed.\n')
