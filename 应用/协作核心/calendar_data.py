"""Turn a schema-1 heatmap report into per-day calendar data for an explicit filter.

Only same project/agent/model/metric/quality cells of one date are aggregated;
different metrics or provenance are never summed. Missing hours stay missing
(no zero filling) and a day without observations reports value null / count 0.
Offline: no network, account files or model calls.
"""
import argparse
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

from heatmap import METRICS
from usage_import import require_input, require_output

CELL_FIELDS = {'date', 'hour', 'agent', 'model', 'metric', 'quality', 'value', 'observations'}
QUALITIES = {'actual', 'estimated', 'unknown'}
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
MAX_DAYS = 366


def _text(value, what):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('invalid %s' % what)
    return value


def _date(value, what):
    if not isinstance(value, str) or not DAY.fullmatch(value):
        raise ValueError('invalid %s date' % what)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError('invalid %s date' % what) from None


def _cells(report):
    if not isinstance(report, dict) or type(report.get('schema')) is not int or report['schema'] != 1:
        raise ValueError('unknown report schema')
    if not isinstance(report.get('cells'), list):
        raise ValueError('invalid report schema')
    return report['cells']


def _cell(item):
    if not isinstance(item, dict) or set(item) != CELL_FIELDS:
        raise ValueError('invalid cell schema')
    _date(item['date'], 'cell')
    hour, count, value = item['hour'], item['observations'], item['value']
    if type(hour) is not int or not 0 <= hour <= 23:
        raise ValueError('invalid hour')
    if type(count) is not int or count < 1:
        raise ValueError('invalid observations')
    for field in ('agent', 'model'):
        if not isinstance(item[field], str) or not item[field].strip():
            raise ValueError('invalid cell %s' % field)
    if not isinstance(item['metric'], str) or item['metric'] not in METRICS:
        raise ValueError('invalid cell metric')
    quality = item['quality']
    if not isinstance(quality, str) or quality not in QUALITIES:
        raise ValueError('invalid quality')
    if quality == 'unknown':
        if value is not None:
            raise ValueError('unknown usage requires null')
        return item
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('invalid value')
    if item['metric'] != 'duration_ms' and type(value) is not int:
        raise ValueError('token and request counts require integers')
    return item


def calendar_data(report, agent, model, metric, quality, start, end):
    """Return {schema:1,...,days:[...]} for exactly one agent/model/metric/quality."""
    for name, value in (('agent', agent), ('model', model)):
        _text(value, name)
    if not isinstance(metric, str) or metric not in METRICS:
        raise ValueError('invalid metric')
    if not isinstance(quality, str) or quality not in QUALITIES:
        raise ValueError('invalid quality')
    first, last = _date(start, 'start'), _date(end, 'end')
    if last < first or (last - first).days + 1 > MAX_DAYS:
        raise ValueError('invalid date range')
    cells = _cells(report)
    project = report.get('project')
    _text(project, 'project')
    buckets = {}
    for item in cells:
        _cell(item)
        if (item['agent'], item['model'], item['metric'], item['quality']) != (agent, model, metric, quality):
            continue
        if not first.isoformat() <= item['date'] <= last.isoformat():
            continue
        hours = buckets.setdefault(item['date'], {})
        if item['hour'] in hours:
            raise ValueError('duplicate hour in one group')
        hours[item['hour']] = dict(item)
    days = []
    for offset in range((last - first).days + 1):
        name = (first + timedelta(days=offset)).isoformat()
        hours = [dict(buckets[name][key]) for key in sorted(buckets[name])] if name in buckets else []
        total = sum(item['observations'] for item in hours)
        known = [item['value'] for item in hours if item['value'] is not None]
        value = sum(known) if hours and len(known) == len(hours) else None
        days.append({'date': name, 'value': value, 'observations': total, 'hours': hours})
    return {'schema': 1, 'project': project, 'agent': agent, 'model': model, 'metric': metric,
            'quality': quality, 'start': first.isoformat(), 'end': last.isoformat(), 'days': days}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build per-day calendar data from a schema-1 heatmap report.')
    parser.add_argument('--input', required=True)
    parser.add_argument('--agent', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--metric', required=True)
    parser.add_argument('--quality', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args(argv)
    try:
        source, target = Path(require_input(args.input)), Path(require_output(args.output))
        if source == target or (target.exists() and source.samefile(target)):
            raise ValueError('input and output must differ')
        if source.stat().st_size > 10 * 1024 * 1024:
            raise ValueError('input exceeds 10 MiB')
        report = json.loads(source.read_text(encoding='utf-8-sig'))
        data = calendar_data(report, args.agent, args.model, args.metric, args.quality,
                             args.start, args.end)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8', newline='\n')
    except (ValueError, OSError, TypeError, RecursionError):
        parser.exit(2, 'Invalid calendar request or inaccessible file; raw contents are not displayed.\n')


if __name__ == '__main__':
    main()
