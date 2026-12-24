"""Local usage event JSONL -> deterministic hourly report and offline HTML.

Explicit inputs only, no account files, transcripts, network or model calls.
Each metric is a separate observation; quota snapshots must never be summed.
"""
import argparse
import html
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

METRICS = {'input_tokens', 'output_tokens', 'reasoning_tokens', 'cache_read_tokens',
           'duration_ms', 'requests'}
FIELDS = {'id', 'timestamp', 'project', 'agent', 'model', 'metric', 'value', 'quality', 'source'}


def aggregate(events, project, offset_minutes=480):
    if type(offset_minutes) is not int or not -720 <= offset_minutes <= 840:
        raise ValueError('invalid timezone offset')
    if not isinstance(project, str) or not project:
        raise ValueError('explicit project required')
    zone = timezone(timedelta(minutes=offset_minutes))
    seen, buckets = {}, {}
    for event in events:
        if not isinstance(event, dict) or set(event) != FIELDS:
            raise ValueError('invalid usage schema; metadata only')
        for field in FIELDS - {'value'}:
            if not isinstance(event[field], str) or not event[field].strip():
                raise ValueError('invalid event field')
        if event['metric'] not in METRICS or event['quality'] not in {'actual', 'estimated', 'unknown'}:
            raise ValueError('invalid metric or provenance')
        value = event['value']
        if event['quality'] == 'unknown':
            if value is not None:
                raise ValueError('unknown usage requires null')
        elif type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('usage must be finite and nonnegative')
        elif event['metric'] != 'duration_ms' and type(value) is not int:
            raise ValueError('token and request counts require integers')
        stamp = datetime.fromisoformat(event['timestamp'].replace('Z', '+00:00'))
        if stamp.utcoffset() is None:
            raise ValueError('timestamp must include timezone')
        # Identity belongs to a source; conflicting duplicates are never summed.
        identity = (event['source'], event['id'])
        if identity in seen:
            if seen[identity] != event:
                raise ValueError('conflicting duplicate event')
            continue
        seen[identity] = event
        if event['project'] != project:
            continue
        local = stamp.astimezone(zone)
        key = (local.date().isoformat(), local.hour, event['agent'], event['model'], event['metric'], event['quality'])
        cell = buckets.setdefault(key, {'value': None if value is None else 0, 'observations': 0})
        cell['observations'] += 1
        if value is not None:
            cell['value'] += value
    cells = [dict(zip(('date','hour','agent','model','metric','quality'), key), **buckets[key]) for key in sorted(buckets)]
    return {'schema': 1, 'project': project, 'offset_minutes': offset_minutes, 'cells': cells,
            'note': 'Only observed buckets; missing hours are no data, never zero. Not hardware FLOPS or subscription quota.'}


def render(report):
    esc = lambda text: html.escape(str(text), quote=True)
    groups = {}
    for cell in report['cells']:
        key = tuple(cell[k] for k in ('agent','model','metric','quality'))
        groups.setdefault(key, []).append(cell)
    pieces = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
              '<meta name="viewport" content="width=device-width, initial-scale=1">',
              '<title>本地算力用量热力图</title><style>body{font:15px system-ui;background:#101820;color:#e8edf2;padding:24px}table{border-collapse:collapse;margin:16px 0}td,th{padding:6px;border:1px solid #43515e}td{min-width:26px;text-align:center}caption{text-align:left;padding:10px}small{color:#bac8d2}</style>',
              '<h1>算力用量 · 小时热力图</h1><p>项目：' + esc(report['project']) + '</p>',
              '<p>按模型、指标及实测/估算分别显示。— 无数据；? 用量未知；0 已观察到零。颜色只在同一组内比较，不代表模型质量、硬件算力或剩余额度。</p>']
    for key, cells in sorted(groups.items()):
        maximum = max((c['value'] or 0 for c in cells), default=0)
        lookup = {(c['date'], c['hour']): c for c in cells}
        pieces.append('<table><caption>' + esc(' / '.join(key)) + '</caption><tr><th>日期 / 小时</th>' + ''.join('<th>%02d</th>' % h for h in range(24)) + '</tr>')
        for date in sorted({c['date'] for c in cells}):
            pieces.append('<tr><th>' + esc(date) + '</th>')
            for hour in range(24):
                cell = lookup.get((date, hour))
                value = cell['value'] if cell else None
                label = '—' if not cell else '?' if value is None else str(value)
                alpha = 0 if value is None or not maximum else round(value / maximum * 0.75, 3)
                title = '无数据' if not cell else '%s；观测数 %s' % (label, cell['observations'])
                pieces.append('<td style="background:rgba(36,180,135,%s)" title="%s">%s</td>' % (alpha, esc(title), esc(label)))
            pieces.append('</tr>')
        pieces.append('</table>')
    if not groups:
        pieces.append('<p>尚无符合项目条件的数据。</p>')
    return ''.join(pieces) + '<small>离线脚本生成；未发送数据或调用模型。时区偏移（分钟）：%s</small></html>' % report['offset_minutes']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--project', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--html', type=Path)
    args = parser.parse_args()
    paths = [args.input.resolve(), args.output.resolve()] + ([args.html.resolve()] if args.html else [])
    if len(paths) != len(set(paths)):
        parser.error('input and outputs must be distinct')
    try:
        if args.input.stat().st_size > 10 * 1024 * 1024:
            raise ValueError('input exceeds 10 MiB')
        events = [json.loads(line) for line in args.input.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
        report = aggregate(events, args.project)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        if args.html:
            args.html.write_text(render(report), encoding='utf-8')
    except (ValueError, OSError):
        parser.exit(2, 'Invalid usage metadata or inaccessible file; no raw content displayed.\n')


if __name__ == '__main__':
    main()
