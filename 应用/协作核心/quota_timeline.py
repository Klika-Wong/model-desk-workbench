"""Validate explicit quota snapshots; never convert quota percent into tokens.

Comparisons require identical account scope, provider, model/bucket and window.
Unknown values, changed reset boundaries and counter decreases remain explicit.
No network, credential lookup, automatic resets or model switching.
"""
from datetime import datetime
import math


def validate(snapshot):
    fields = {'id','timestamp','provider','account_scope','bucket','window_minutes',
              'resets_at','used_percent','source'}
    if not isinstance(snapshot, dict) or set(snapshot) != fields:
        raise ValueError('invalid snapshot schema')
    for key in ('id','provider','account_scope','bucket','source'):
        if not isinstance(snapshot[key], str) or not snapshot[key].strip():
            raise ValueError('invalid scope or provenance')
    for key in ('timestamp', 'resets_at'):
        value = snapshot[key]
        if value is None and key == 'resets_at':
            continue
        if not isinstance(value, str):
            raise ValueError('invalid timestamp')
        parsed = datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.utcoffset() is None:
            raise ValueError('timezone required')
    if type(snapshot['window_minutes']) is not int or snapshot['window_minutes'] <= 0:
        raise ValueError('invalid window')
    used = snapshot['used_percent']
    if used is not None and (type(used) not in (int,float) or not math.isfinite(used) or not 0 <= used <= 100):
        raise ValueError('invalid quota percentage')
    return dict(snapshot)


def timeline(snapshots):
    seen, previous, rows = {}, {}, []
    def moment(value):
        return datetime.fromisoformat(value.replace('Z','+00:00')) if value else None
    checked = [validate(item) for item in snapshots]
    for item in sorted(checked, key=lambda s:(moment(s['timestamp']),s['id'])):
        identity = (item['provider'],item['account_scope'],item['id'])
        if identity in seen:
            if seen[identity] != item:
                raise ValueError('conflicting snapshot identity')
            continue
        seen[identity] = item
        key = tuple(item[k] for k in ('provider','account_scope','bucket','window_minutes'))
        prior = previous.get(key)
        used = item['used_percent']
        status, delta = 'initial', None
        if used is None:
            status = 'unknown'
        elif prior:
            if moment(prior['timestamp']) == moment(item['timestamp']):
                status = 'ambiguous_same_time'
            elif prior['used_percent'] is None:
                status = 'previous_unknown'
            elif not item['resets_at'] or not prior['resets_at']:
                status = 'cycle_unknown'
            elif moment(item['resets_at']) != moment(prior['resets_at']):
                status = 'cycle_changed'
            elif used < prior['used_percent']:
                status = 'counter_decreased'
            else:
                status, delta = 'comparable', used-prior['used_percent']
        rows.append(dict(item,remaining_percent=None if used is None else 100-used,
                         comparison=status,delta_percentage_points=delta))
        previous[key] = item
    return {'schema':1,'snapshots':rows,
            'note':'Quota snapshots, not token usage. Decreases never imply recovered credits without provider evidence.'}


if __name__ == '__main__':
    import argparse
    import json
    from pathlib import Path
    from usage_import import require_input, require_output
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True)
    parser.add_argument('--output',required=True)
    args = parser.parse_args()
    try:
        source,target = Path(require_input(args.input)),Path(require_output(args.output))
        if source == target or source.stat().st_size > 1024*1024:
            raise ValueError('invalid file scope')
        report = timeline(json.loads(source.read_text(encoding='utf-8-sig')))
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    except (ValueError,OSError,TypeError):
        parser.exit(2,'Invalid snapshot metadata; raw contents are not displayed.\n')
