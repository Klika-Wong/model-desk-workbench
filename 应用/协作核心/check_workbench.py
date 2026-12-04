"""Check a running project's local preview without issuing write requests."""
import argparse
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check(project, port):
    root = Path(project).resolve(strict=True)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    base = f'http://127.0.0.1:{port}'
    today = datetime.now(timezone(timedelta(hours=8))).date()
    counts = {}

    def read(path):
        with opener.open(base + path, timeout=5) as response:
            if response.status != 200:
                raise ValueError('unexpected HTTP status')
            return response.read()

    if b'id="taskDetailPanel"' not in read('/'):
        raise ValueError('workbench page marker missing')
    for label, path in (
        ('status', 'status'),
        ('context', 'project-context'),
        ('calls', 'calls?limit=1'),
        ('calendar', f'calendar?start={today}&end={today}'),
        ('handoff', 'handoff'),
    ):
        try:
            data = json.loads(read('/api/workbench/' + path))
            if Path(data['project']).resolve() != root:
                raise ValueError('project mismatch')
            if label == 'status':
                if data['connected'] is not True:
                    raise ValueError('disconnected')
                counts['tasks'] = data['counts']
            elif label == 'context':
                if data['sha256'] != hashlib.sha256((root / 'PROJECT_CONTEXT.md').read_bytes()).hexdigest():
                    raise ValueError('context hash mismatch')
            elif label == 'calls':
                counts['call_records'] = data['total']
            elif label == 'calendar':
                if [day['date'] for day in data['days']] != [today.isoformat()]:
                    raise ValueError('calendar date mismatch')
            elif label == 'handoff':
                digest = data.pop('sha256')
                raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
                if digest != hashlib.sha256(raw).hexdigest():
                    raise ValueError('handoff hash mismatch')
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ValueError(f'{label}: invalid or unavailable response ({type(exc).__name__})') from None
        except ValueError as exc:
            raise ValueError(f'{label}: {exc}') from None
    return {'ok': True, **counts}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--port', type=int, default=18771)
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.project, args.port)))
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Workbench check failed ({type(exc).__name__}): {exc}\n')
