"""Render a quota_timeline() report as a self-contained HTML fragment.

Input must be the JSON output of ``quota_timeline.timeline()`` (schema 1):
per-snapshot used/remaining percent, reset boundary and same-cycle comparison
in percentage points. Quota is never summed with tokens, converted to tokens or
refetched. Output holds only the fragment -- the caller wraps the document.
"""
import argparse
import html
import json
import math
from datetime import datetime
from pathlib import Path

from usage_import import require_input, require_output

FIELDS = {'id', 'timestamp', 'provider', 'account_scope', 'bucket', 'window_minutes',
          'resets_at', 'used_percent', 'source', 'remaining_percent', 'comparison',
          'delta_percentage_points'}
TEXT = ('id', 'timestamp', 'provider', 'account_scope', 'bucket', 'source')
STATUS = {'initial', 'unknown', 'comparable', 'previous_unknown', 'cycle_unknown',
          'cycle_changed', 'counter_decreased', 'ambiguous_same_time'}
COLS = ('时间', '提供方', '账户范围', '额度桶', '窗口(分钟)', '已用/剩余', '重置时间', '比较', '变化(百分点)')
# Lexical refusals applied before any write: hidden files, environment files and
# credential-like names (same vocabulary as the shared guard, matched on segments).
DENY_NAMES = {'credentials', 'credential', 'secrets', 'secret', 'password', 'passwd', 'token',
              'apikey', 'id_rsa', 'id_dsa', 'id_ecdsa', 'id_ed25519'}
DENY_SUFFIXES = ('.pem', '.key', '.pfx', '.p12', '.crt', '.der', '.p8', '.kdbx',
                 '.jks', '.keystore', '.cred', '.credential', '.credentials',
                 '.token', '.auth')


def _segments(path):
    return [part.rstrip('. ').casefold() for part in str(path).replace('\\', '/').split('/') if part]


def _refuse_target(path):
    """Refuse unsafe *path* text before anything is written."""
    if not isinstance(path, (str, Path)):
        raise ValueError('invalid file scope')
    text = str(path)
    if not text.strip() or '\x00' in text:
        raise ValueError('invalid file scope')
    for name in _segments(text):
        if name == '.model-desk':
            raise ValueError('refused target')
        if name in DENY_NAMES or name.split('.')[0] in DENY_NAMES:
            raise ValueError('refused target')
        if name.endswith(DENY_SUFFIXES):
            raise ValueError('refused target')
        if name.startswith('.'):
            raise ValueError('refused target')
    return path


def _moment(value, what):
    if not isinstance(value, str):
        raise ValueError('invalid %s' % what)
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('invalid %s' % what) from None
    if parsed.utcoffset() is None:
        raise ValueError('invalid %s' % what)
    return parsed


def _percent(value, what, optional):
    if value is None and optional:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
        raise ValueError('invalid %s' % what)
    return value


def _number(value):
    return ('%.2f' % value).rstrip('0').rstrip('.')


def _text(value):
    return html.escape(value, quote=True)


def _check(report):
    if not isinstance(report, dict) or set(report) != {'schema', 'snapshots', 'note'}:
        raise ValueError('invalid report schema')
    if type(report['schema']) is not int or report['schema'] != 1:
        raise ValueError('unknown report schema')
    if not isinstance(report['note'], str) or not isinstance(report['snapshots'], list):
        raise ValueError('invalid report schema')
    rows = []
    for item in report['snapshots']:
        if not isinstance(item, dict) or set(item) != FIELDS:
            raise ValueError('invalid snapshot schema')
        for key in TEXT:
            if not isinstance(item[key], str) or not item[key].strip():
                raise ValueError('invalid snapshot identity')
        moment = _moment(item['timestamp'], 'timestamp')
        window = item['window_minutes']
        if type(window) is not int or window <= 0:
            raise ValueError('invalid window')
        used = _percent(item['used_percent'], 'quota percentage', optional=True)
        remaining = _percent(item['remaining_percent'], 'quota percentage', optional=True)
        if (used is None) != (remaining is None) or (
                remaining is not None and not math.isclose(used + remaining, 100, abs_tol=1e-6)):
            raise ValueError('invalid quota percentage')
        status = item['comparison']
        if not isinstance(status, str) or status not in STATUS:
            raise ValueError('invalid comparison')
        delta = item['delta_percentage_points']
        # Match timeline() output: only 'comparable' carries a delta, in 0..100;
        # every other status leaves it null.
        if delta is not None and (type(delta) not in (int, float) or not math.isfinite(delta)
                                  or not 0 <= delta <= 100):
            raise ValueError('invalid delta')
        # 'unknown' means an unknown used percent; a known percent needs a real status.
        if status == 'unknown':
            if used is not None:
                raise ValueError('invalid comparison')
        elif used is None:
            raise ValueError('invalid comparison')
        # timeline() emits a delta exactly for same-cycle 'comparable' rows.
        if (status == 'comparable') != (delta is not None):
            raise ValueError('invalid delta')
        resets = item['resets_at']
        if resets is not None:
            _moment(resets, 'resets_at')
        rows.append((moment, item, used, remaining, delta))
    return rows


def render_quota(report):
    """Return an HTML *fragment* (no doctype/html/head/body) for *report*."""
    rows = sorted(_check(report), key=lambda row: (row[0], row[1]['id']))
    out = ['<section class="quota-report"><h2>额度快照 · 时间线</h2>',
           '<p class="quota-note">%s</p>' % _text(report['note']),
           '<table><thead><tr>%s</tr></thead><tbody>' % ''.join(
               '<th>%s</th>' % _text(name) for name in COLS)]
    for _, item, used, remaining, delta in rows:
        quota = '未知' if used is None else '%s%% / %s%%' % (_number(used), _number(remaining))
        out.append('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%s</td>'
                   '<td>%s</td><td>%s</td><td>%s</td></tr>' % (
                       _text(item['timestamp']), _text(item['provider']),
                       _text(item['account_scope']), _text(item['bucket']),
                       item['window_minutes'], _text(quota),
                       _text(item['resets_at'] if item['resets_at'] is not None else '未知'),
                       _text(item['comparison']),
                       '—' if delta is None else _text(_number(delta))))
    if not rows:
        out.append('<tr><td colspan="%d">无快照。</td></tr>' % len(COLS))
    out.append('</tbody></table><p class="quota-note">百分点为同一账户、提供方、额度桶与窗口内的差异；'
               '非 token 用量，下降不代表额度已恢复。</p><p class="quota-note">离线渲染；未联网、未读取凭证。</p></section>')
    return ''.join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Render a schema-1 quota timeline report as an HTML fragment.')
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args(argv)
    try:
        _refuse_target(args.input)
        _refuse_target(args.output)
        source, target = Path(require_input(args.input)), Path(require_output(args.output))
        if source == target or source.stat().st_size > 1024 * 1024:
            raise ValueError('invalid file scope')
        report = json.loads(source.read_text(encoding='utf-8-sig'))
        target.write_text(render_quota(report), encoding='utf-8', newline='\n')
    except (ValueError, OSError, TypeError, RecursionError):
        parser.exit(2, 'Invalid quota report or inaccessible file; raw contents are not displayed.\n')


if __name__ == '__main__':
    main()
