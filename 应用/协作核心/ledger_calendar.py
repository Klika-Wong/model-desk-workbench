"""CallLedger.export() (schema 1) -> per-day/per-hour calendar data for the UI.

Offline and pure: no network, no account files, no model calls, no persistence.
Every observation keeps its own source, metric and quality; different metrics,
sources, qualities, versions, usage profiles, accounts or (unknown-identity)
calls are never merged. Only instrumented calls contribute their recorded_at;
imported rows carry an import time, not an occurrence time, and are excluded.
Missing/unknown is not zero. This is not full-host metering, a model-quality
score or a remaining quota, and no request/duration/cost figure is inferred.
"""
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone

from call_ledger import METRICS

SCHEMA = 1
GRANULARITY = 'client_invocation'
COVERAGE = 'instrumented ledger entries only; no full-host coverage claim'
NOTE = ('仅含本项目已接入的调用观测：不是全宿主计量、模型质量结论或剩余额度；'
        '不同指标/来源/质量/模型/版本/计量口径/账号不合计，未知不等于 0，缺失小时不外推。')
# The desktop UI renders recorded_at in Asia/Singapore (UTC+8); bucketing by the
# same fixed offset keeps day/hour boundaries consistent with the ledger view.
ZONE = timezone(timedelta(hours=8))
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
MAX_DAYS = 366
MAX_CALLS = 10000
MAX_FIELD = 200
EXPORT_FIELDS = {'schema', 'project', 'granularity', 'coverage', 'calls'}
RECORD_FIELDS = {'id', 'metadata', 'recorded_at', 'result', 'review'}
RESULT_FIELDS = {'outcome', 'duration_ms', 'cost', 'provider_request_count', 'observations'}
OBSERVATION_FIELDS = {'id', 'metric', 'value', 'quality', 'source'}
IDENTITY = ('agent', 'model', 'usage_profile')
OUTCOMES = ('completed', 'failed', 'interrupted')
QUALITIES = ('actual', 'estimated', 'unknown')
EXCLUSION_ORDER = ('origin_not_instrumented', 'in_progress', 'outside_range')


def _date(value, what):
    if not isinstance(value, str) or not DAY.fullmatch(value):
        raise ValueError('invalid %s date' % what)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError('invalid %s date' % what) from None


def _text(value):
    """A usable identifier string (bounded, no control characters) or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_FIELD or any(not ch.isprintable() for ch in text):
        return None
    return text


def _digest(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value):
        return value
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                         allow_nan=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _stamp(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('invalid recorded_at')
    text = value[:-1] + '+00:00' if value.endswith('Z') else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError('invalid recorded_at') from None
    if parsed.utcoffset() is None:
        raise ValueError('recorded_at must include a timezone')
    return parsed


def _observations(entries, call_id):
    """Validate result.observations, drop exact duplicates, refuse conflicts."""
    if not isinstance(entries, list):
        raise ValueError('invalid observations list')
    unique = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != OBSERVATION_FIELDS:
            raise ValueError('invalid observation schema')
        source, obs_id = _text(entry['source']), _text(entry['id'])
        if source is None or obs_id is None:
            raise ValueError('invalid observation identity')
        metric, quality, value = entry['metric'], entry['quality'], entry['value']
        if not isinstance(metric, str) or metric not in METRICS:
            raise ValueError('invalid observation metric')
        if not isinstance(quality, str) or quality not in QUALITIES:
            raise ValueError('invalid observation quality')
        if quality == 'unknown':
            if value is not None:
                raise ValueError('unknown value must be null')
        elif type(value) is not int or value < 0:
            raise ValueError('nonnegative integer counters required')
        row = dict(source=source, observation_id=obs_id, metric=metric, quality=quality,
                   value=value, call_id=call_id)
        seen = unique.setdefault((source, obs_id, metric), [])
        if row not in seen and any(item['quality'] != quality or item['value'] != value
                                   for item in seen):
            raise ValueError('conflicting observation')
        if row not in seen:
            seen.append(row)
    return [row for key in sorted(unique) for row in unique[key]]


def _record(call):
    if not isinstance(call, dict) or set(call) != RECORD_FIELDS:
        raise ValueError('invalid call record schema')
    call_id, metadata = call['id'], call['metadata']
    if _text(call_id) is None:
        raise ValueError('invalid call id')
    if not isinstance(metadata, dict) or any(_text(metadata.get(key)) is None for key in IDENTITY):
        raise ValueError('missing required identity')
    if 'record_origin' in metadata and metadata['record_origin'] is not None \
            and _text(metadata['record_origin']) is None:
        raise ValueError('invalid record_origin')
    result = call['result']
    if result is None:
        return call_id, metadata, None
    route_fields = {"logical_call_id", "requested_config", "applied_config", "failover_attempts"}
    if not isinstance(result, dict) or set(result) - route_fields != RESULT_FIELDS:
        raise ValueError('invalid terminal result schema')
    if not isinstance(result['outcome'], str) or result['outcome'] not in OUTCOMES:
        raise ValueError('invalid terminal outcome')
    return call_id, metadata, result


def _group(call_id, metadata):
    """Metering group identity for (agent, model, usage_profile, version, account, source).

    Missing version/account_alias does not prove mergeability: such calls are
    isolated under their own call ID and labelled unknown. `model` stays as
    recorded; `agent` becomes a one-line metering-group label and the canonical
    group key is a digest of the full group identity.
    """
    isolated = _text(metadata.get('version')) is None or _text(metadata.get('account_alias')) is None
    base = dict(agent=_text(metadata['agent']), model=_text(metadata['model']),
                usage_profile=_text(metadata['usage_profile']),
                version=_text(metadata.get('version')),
                account_alias=_text(metadata.get('account_alias')))

    def make(source):
        meta = dict(base, source=source)
        digest = _digest([meta, call_id if isolated else None])
        if isolated:
            group_key = 'call/' + call_id + '/' + digest
        else:
            group_key = 'g/' + _digest([meta[key] for key in IDENTITY] +
                                       [meta['version'], meta['account_alias'], source])
        parts = [meta['agent'][:24], meta['usage_profile'][:24],
                 'version未知' if meta['version'] is None else meta['version'][:8],
                 'account未知' if meta['account_alias'] is None else meta['account_alias'][:16],
                 source[:24], digest[:16]]
        if isolated:
            parts.append('独立调用:%s' % call_id[:8])
        identity = dict(
            group_key=group_key,
            agent=' · '.join(parts),
            source_detail='源 %s；agent 为计量组标识，model 保持原值未改写；版本/账号缺失时按调用隔离'
                          % source)
        return group_key, identity, meta

    return make


def _empty_day(day):
    return dict(date=day.isoformat(), value=None, observations=[], hours=[])


def _call_rows(call, excluded):
    """Validate one export record; return () when it cannot contribute an occurrence."""
    call_id, metadata, result = _record(call)
    if result is None:
        excluded['in_progress'] += 1
        return ()
    origin = metadata.get('record_origin')
    if origin is not None and origin != 'instrumented':
        excluded['origin_not_instrumented'] += 1
        return ()
    local = _stamp(call['recorded_at']).astimezone(ZONE)
    observations = _observations(result['observations'], call_id)
    if not observations:
        return ()
    return [(call_id, metadata, result, local, local.date().isoformat(), observations)]


def build_calendar(export, start, end):
    """Return {schema:1, project, start, end, days, groups, excluded_counts, note}."""
    first, last = _date(start, 'start'), _date(end, 'end')
    span = (last - first).days + 1
    if span < 1 or span > MAX_DAYS:
        raise ValueError('invalid date range')
    if not isinstance(export, dict) or set(export) != EXPORT_FIELDS:
        raise ValueError('invalid export schema')
    if type(export['schema']) is not int or export['schema'] != SCHEMA:
        raise ValueError('unknown export schema')
    project = export['project']
    if _text(project) is None or not isinstance(export['calls'], list):
        raise ValueError('invalid export project or calls')
    if len(export['calls']) > MAX_CALLS:
        raise ValueError('too many calls')

    excluded = {reason: 0 for reason in EXCLUSION_ORDER}
    days = [_empty_day(first + timedelta(days=offset)) for offset in range(span)]
    by_date = {day['date']: day for day in days}
    rows, seen_calls = [], set()
    for call in export['calls']:
        try:
            call_id = call.get('id') if isinstance(call, dict) else None
            if _text(call_id) is None or call_id in seen_calls:
                raise ValueError('duplicate or invalid call id')
            seen_calls.add(call_id)
            rows.extend(_call_rows(call, excluded))
        except ValueError:
            raise ValueError('invalid call record') from None

    buckets, groups, seen_observations = {}, {}, {}
    for call_id, metadata, result, local, date_key, observations in rows:
        if date_key not in by_date:
            excluded['outside_range'] += 1
            continue
        for row in observations:
            group_key, identity, meta = _group(call_id, metadata)(row['source'])
            observation_key = (row['source'], row['observation_id'], row['metric'])
            observation_value = (group_key, date_key, local.hour, row['quality'], row['value'])
            if observation_key in seen_observations:
                if seen_observations[observation_key] != observation_value:
                    raise ValueError('conflicting observation')
                continue
            seen_observations[observation_key] = observation_value
            groups.setdefault(group_key, dict(meta, **identity, execution_agent=meta['agent']))
            key = (date_key, local.hour, group_key, row['source'], row['metric'], row['quality'], call_id, row['observation_id'])
            cell = buckets.get(key)
            if cell is None:
                cell = buckets[key] = dict(
                    hour=local.hour, agent=identity['agent'], model=meta['model'],
                    metric=row['metric'], quality=row['quality'],
                    value=None if row['quality'] == 'unknown' else 0, observations=[])
            if row['value'] is not None:
                cell['value'] += row['value']
            cell['observations'].append(dict(
                source=row['source'],
                detail='call %s · observation %s · %s/%s/%s' % (row['call_id'], row['observation_id'],
                                                               row['source'], row['metric'],
                                                               row['quality'])))

    for key in sorted(buckets):
        cell = buckets[key]
        cell['observations'].sort(key=lambda item: (item['source'], item['detail']))
        by_date[key[0]]['hours'].append(cell)
    for day in days:
        day['hours'].sort(key=lambda h: (h['hour'], h['agent'], h['metric'], h['quality']))

    return dict(schema=SCHEMA, project=project, granularity=GRANULARITY, coverage=COVERAGE,
                start=first.isoformat(), end=last.isoformat(), days=days,
                groups=[groups[key] for key in sorted(groups)],
                excluded_counts=excluded, note=NOTE)
