"""Run one explicitly requested OpenCode job, retain usage metadata only.

No retries, no automatic permissions, no model substitution. Prompt is read
from an explicit task file. stdout is parsed in memory, never logged verbatim.
"""
import argparse
import json
import subprocess
import hashlib
import time
import uuid
from pathlib import Path
from call_ledger import CallLedger
from usage_import import import_events, require_project, require_output, require_input, _identifier


def capture(executable, project, model, task_file, output, *, call_metadata=None):
    project = require_project(project)
    model = _identifier(model, 'model')
    executable = Path(executable).resolve(strict=True)
    task_file = Path(require_input(task_file)).resolve(strict=True)
    output = Path(require_output(output))
    if output in (task_file, executable):
        raise ValueError('output cannot overwrite task')
    if output.exists():
        raise ValueError('capture output must be a new file')
    if task_file.stat().st_size > 32768:
        raise ValueError('task exceeds 32 KiB')
    prompt = task_file.read_text(encoding='utf-8-sig')
    call_id = uuid.uuid4().hex
    metadata = dict(task_id=call_id, phase='unknown', attempt=1,
                    prompt_digest=hashlib.sha256(prompt.encode('utf-8')).hexdigest())
    metadata.update(call_metadata or {})
    metadata.update(agent='opencode', model=model, usage_profile='opencode-step-finish-v1',
                    prompt_digest=hashlib.sha256(prompt.encode('utf-8')).hexdigest())
    ledger = CallLedger(project)
    ledger.begin(call_id, metadata)
    started = time.monotonic()
    process = None
    observations = []
    rows, total = [], 0
    try:
        process = subprocess.Popen([str(executable), 'run', '--model', model, '--format', 'json', prompt],
                                   cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, encoding='utf-8', errors='strict',
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        for line in process.stdout:
            total += len(line.encode('utf-8'))
            if total > 10 * 1024 * 1024:
                raise ValueError('event output exceeds bounded capture')
            event = json.loads(line)
            if event.get('type') == 'step_finish':
                imported = import_events([event], project, model)
                rows.extend(imported)
                observations.extend({key: row[key] for key in ('id','metric','value','quality','source')}
                                    for row in imported)
                cache = event['part'].get('tokens', {}).get('cache')
                if cache is not None and not isinstance(cache, dict):
                    raise ValueError('invalid cache counters')
                cache_write = cache.get('write') if cache else None
                if cache_write is not None and (type(cache_write) is not int or cache_write < 0):
                    raise ValueError('invalid cache-write count')
                observations.append(dict(id=imported[0]['id']+':cache-write', metric='cache_write_tokens',
                    value=cache_write, quality='unknown' if cache_write is None else 'actual',
                    source='opencode-cli-step-finish'))
        code = process.wait()
    except BaseException as error:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        ledger.finish(call_id, 'interrupted' if isinstance(error, (KeyboardInterrupt, SystemExit)) else 'failed',
                      round((time.monotonic()-started)*1000), observations)
        raise
    finally:
        if process is not None:
            process.stdout.close()
    ledger.finish(call_id, 'completed' if code == 0 else 'failed',
                  round((time.monotonic()-started)*1000), observations)
    output.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in rows), encoding='utf-8')
    return {'call_id': call_id, 'exit_code': code, 'usage_events': len(rows), 'execution_completed': code == 0,
            'note': 'Reported step counters only; transport retries and missing counters may be unreported.'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('executable', 'project', 'model', 'task-file', 'output'):
        parser.add_argument('--'+name, required=True)
    parser.add_argument('--metadata-file', help='Optional bounded JSON metadata for task/attempt/control linkage')
    args = parser.parse_args()
    try:
        metadata = None
        if args.metadata_file:
            path = Path(require_input(args.metadata_file))
            if path.stat().st_size > 16384:
                raise ValueError('metadata exceeds bound')
            metadata = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(metadata, dict):
                raise ValueError('metadata object required')
        print(json.dumps(capture(args.executable, args.project, args.model, args.task_file,
                                 args.output, call_metadata=metadata)))
    except (ValueError, OSError):
        parser.exit(2, 'Capture failed; raw process output is not displayed.\n')
