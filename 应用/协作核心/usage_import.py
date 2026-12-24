"""OpenCode CLI event JSONL -> per-metric usage events (JSONL) for heatmap.py.

Source schema (as emitted by the OpenCode CLI, verified shape)::

    {"type":"step_finish","timestamp":1764914640123,"sessionID":"ses_...",
     "part":{"id":"prt_...","tokens":{"input":10,"output":5,"reasoning":3,
                                       "cache":{"read":7,"write":2}}}}

Identity, timestamp, session and token counters live at the *top level* of the
record and inside ``part``; there is **no** ``payload`` wrapper and **no**
``part.modelID`` -- the model is never present in the record.  Therefore the
model is never inferred: the caller must supply it explicitly, either via
``--model`` on the CLI or as the third ``import_events`` argument.

Only ``type == "step_finish"`` records contribute.  Message text, tool
arguments/results and reasoning bodies are never read into output or errors.

Each counter becomes its own event.  Tokens are never summed across input,
output, reasoning or cache even though provider semantics may overlap.  An
absent counter yields quality ``unknown`` with value null; an observed integer
zero stays an ``actual`` zero.  Event ids are a stable digest of
(source, sessionID, part.id, metric), so re-running the same input is idempotent.

Output is JSONL: one heatmap event per line (the shape ``heatmap.py`` consumes
and ``run_heatmap.ps1`` expects).  Nothing is fetched from network, provider
APIs, host sessions, accounts, credentials or transcripts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SOURCE = 'opencode-cli-step-finish'
AGENT = 'opencode'
MAX_BYTES = 10 * 1024 * 1024
FIELDS = {'id', 'timestamp', 'project', 'agent', 'model', 'metric', 'value', 'quality', 'source'}
MISSING = object()

# (output metric, path inside part['tokens'])
SLOTS = (
    ('input_tokens', ('input',)),
    ('output_tokens', ('output',)),
    ('reasoning_tokens', ('reasoning',)),
    ('cache_read_tokens', ('cache', 'read')),
)

# Names that must never be read or written, at any path segment.
CREDENTIAL_NAMES = {'credentials', 'credential', 'auth', 'secrets', 'secret', 'password',
                    'passwd', 'apikey', 'cookie', 'cookies', 'session_key', 'tokens',
                    'id_rsa', 'id_dsa', 'id_ecdsa', 'id_ed25519'}
CREDENTIAL_SUFFIXES = ('.pem', '.key', '.pfx', '.p12', '.crt', '.der', '.p8', '.kdbx',
                       '.jks', '.keystore', '.cred', '.credential', '.credentials',
                       '.token', '.auth')


class UsageImportError(ValueError):
    """Rejected import; messages name fields only and never echo content."""


def _segments(path):
    return [part.rstrip('. ').casefold() for part in str(path).replace('\\', '/').split('/') if part]


def _guard(path, *, is_output=False):
    """Resolve *path*, refusing .model-desk and credential-like names anywhere."""
    if not isinstance(path, (str, os.PathLike)):
        raise UsageImportError('path must be a string')
    text = os.fspath(path)
    if not text or not text.strip() or '\x00' in text:
        raise UsageImportError('path is empty or invalid')
    real = os.path.realpath(text)
    for segments in (_segments(text), _segments(real)):
        if '.model-desk' in segments:
            raise UsageImportError('.model-desk access is forbidden')
        for name in segments:
            if name in CREDENTIAL_NAMES or name.split('.')[0] in CREDENTIAL_NAMES or name.endswith(CREDENTIAL_SUFFIXES):
                raise UsageImportError('credential-like path refused')
            if name == '.env' or name.startswith('.env.'):
                raise UsageImportError('environment file refused')
    if not is_output:
        leaf = _segments(real)[-1]
        if leaf.startswith('.'):
            raise UsageImportError('hidden input file refused')
    return real


def require_project(project):
    """Project must be an explicit absolute path to an existing directory."""
    if not isinstance(project, str) or not project.strip():
        raise UsageImportError('explicit project directory required')
    real = _guard(project)
    if not os.path.isabs(project) or not os.path.isdir(real):
        raise UsageImportError('project must be an existing absolute directory')
    return real


def require_input(path):
    real = _guard(path)
    try:
        if not os.path.isfile(real):
            raise UsageImportError('input must be an existing regular file')
        if os.path.getsize(real) > MAX_BYTES:
            raise UsageImportError('input exceeds 10 MiB')
    except OSError:
        raise UsageImportError('input is not readable') from None
    return real


def require_output(path):
    real = _guard(path, is_output=True)
    if os.path.isdir(real):
        raise UsageImportError('output must be a file path, not a directory')
    return real


def _dig(value, path):
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return MISSING
        value = value[key]
    return value


def _count(value):
    """Token counters: real nonnegative integers only; bools and floats refused."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise UsageImportError('token counter must be an integer')
    if value < 0:
        raise UsageImportError('token counter must be nonnegative')
    return value


def _stamp(value):
    """Epoch milliseconds -> UTC ISO-8601 string with explicit timezone."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise UsageImportError('timestamp must be epoch milliseconds')
    if isinstance(value, float):
        if not value.is_integer():
            raise UsageImportError('timestamp must be whole epoch milliseconds')
        value = int(value)
    # Windows rejects negative epochs; bound the range explicitly instead.
    if not 0 < value <= 253402300799999:
        raise UsageImportError('timestamp out of range')
    try:
        moment = datetime.fromtimestamp(value // 1000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise UsageImportError('timestamp out of range') from None
    return moment.strftime('%Y-%m-%dT%H:%M:%S.') + '%03dZ' % (value % 1000)


def _identifier(value, what):
    """Identity fields must be short printable strings, not message bodies."""
    if not isinstance(value, str):
        raise UsageImportError('%s must be a string' % what)
    text = value.strip()
    if not text or len(value) > 200 or any(not ch.isprintable() for ch in value):
        raise UsageImportError('%s is not a usable identifier' % what)
    return text


def _record(tokens, stamp, project, session, part_id, model, metric, path):
    raw = _dig(tokens, path)
    value = None if raw is MISSING else _count(raw)
    digest = hashlib.sha256('\x00'.join((SOURCE, session, part_id, metric)).encode('utf-8'))
    return {
        'id': digest.hexdigest()[:32],
        'timestamp': stamp,
        'project': project,
        'agent': AGENT,
        'model': model,
        'metric': metric,
        'value': value,
        'quality': 'unknown' if value is None else 'actual',
        'source': SOURCE,
    }


def import_events(events, project, model):
    """Convert OpenCode CLI events into per-metric heatmap events (list).

    *events* is an iterable of already-parsed JSON objects.  Records whose
    ``type`` is not ``step_finish`` are counted and skipped without their
    content being inspected.  *project* must be an explicit absolute existing
    directory; it is reported verbatim in every event.  *model* must be a
    caller-supplied identifier -- it is never inferred from the record, API
    metadata or accounts.
    """
    project = require_project(project)
    model = _identifier(model, 'model')
    collected, seen, skipped = [], {}, 0
    for index, event in enumerate(events, 1):
        if not isinstance(event, dict):
            raise UsageImportError('event %d is not a JSON object' % index)
        if event.get('type') != 'step_finish':
            skipped += 1
            continue
        part = event.get('part')
        if not isinstance(part, dict):
            raise UsageImportError('step_finish part must be a JSON object')
        tokens = part.get('tokens')
        if not isinstance(tokens, dict):
            raise UsageImportError('step_finish part.tokens must be a JSON object')
        session = _identifier(event.get('sessionID'), 'sessionID')
        part_id = _identifier(part.get('id'), 'part.id')
        stamp = _stamp(event.get('timestamp'))
        batch = [_record(tokens, stamp, project, session, part_id, model, metric, path)
                 for metric, path in SLOTS]
        # Apply only after the whole record validated, so failures leave no partial state.
        for record in batch:
            identity = (record['source'], record['id'])
            if identity in seen:
                if seen[identity] != record:
                    raise UsageImportError('conflicting duplicate event for %s' % record['metric'])
                continue
            seen[identity] = record
            collected.append(record)
    return collected


def read_events(path):
    """Parse a bounded JSONL file; malformed lines are named but not echoed."""
    try:
        with open(path, 'rb') as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError:
        raise UsageImportError('input is not readable') from None
    if len(raw) > MAX_BYTES:
        raise UsageImportError('input exceeds 10 MiB')
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise UsageImportError('input is not valid UTF-8') from None
    events = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except (ValueError, RecursionError):
            raise UsageImportError('malformed JSONL at line %d' % number) from None
    return events


def to_jsonl(events):
    """Serialise events as JSONL -- one heatmap event per line, no wrapper."""
    return ''.join(json.dumps(event, ensure_ascii=False) + '\n' for event in events)


def convert(path, project, model):
    """Read *path* and return the list of heatmap events."""
    return import_events(read_events(path), project, model)


def _write(path, payload):
    """Atomically write text *path* (outputs may be hidden; inputs may not)."""
    directory = os.path.dirname(path) or '.'
    if not os.path.isdir(directory):
        raise UsageImportError('output directory must exist')
    handle, temporary = tempfile.mkstemp(dir=directory, suffix='.tmp', prefix='.usage_')
    try:
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(payload)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--input', required=True, type=Path,
                        help='explicit OpenCode CLI event JSONL file')
    parser.add_argument('--project', required=True,
                        help='absolute path to the existing project directory')
    parser.add_argument('--model', required=True,
                        help='explicit model identifier supplied by the caller (never inferred)')
    parser.add_argument('--output', type=Path,
                        help='JSONL file for heatmap.py --input; omit to write JSONL to stdout')
    args = parser.parse_args(argv)
    try:
        output = str(args.output) if args.output is not None else None
        source = require_input(args.input)
        require_project(args.project)
        target = require_output(output) if output is not None else None
        if target is not None and source == target:
            raise UsageImportError('input and output must be distinct files')
        payload = to_jsonl(convert(source, args.project, args.model))
        if target is None:
            sys.stdout.buffer.write(payload.encode('utf-8'))
            sys.stdout.buffer.flush()
        else:
            _write(target, payload)
    except (UsageImportError, OSError):
        parser.exit(2, 'Invalid usage metadata or inaccessible file; no raw content displayed.\n')


if __name__ == '__main__':
    main()
