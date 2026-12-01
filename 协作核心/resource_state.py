"""Provider-neutral resource decisions. No account access or automatic dispatch."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ResourceSample:
    account: str
    model: str
    context_limit: int | None = None
    input_tokens: int = 0
    output_reserve: int = 0
    remaining_quota: int | None = None
    request_quota: int = 0
    quota_verified: bool = False
    signal: str = 'none'


def decide(sample, *, warning_ratio=0.8, stop_ratio=0.95):
    """Quota units must be identical; unknown quota never becomes unlimited.

    Signals are normalized by trusted adapters, never inferred from free text.
    A transport failure is unavailable, not quota exhaustion. Recovery needs a
    new verified sample; elapsed time alone cannot restore an account.
    """
    if (not isinstance(sample, ResourceSample)
            or any(not isinstance(v, str) or not v.strip() for v in (sample.account, sample.model))):
        raise ValueError('explicit account and model required')
    if not 0 < warning_ratio < stop_ratio <= 1:
        raise ValueError('invalid thresholds')
    for value in (sample.input_tokens, sample.output_reserve, sample.request_quota):
        if type(value) is not int or value < 0:
            raise ValueError('usage must be a nonnegative integer')
    for value in (sample.context_limit, sample.remaining_quota):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError('invalid capacity')
    if sample.context_limit == 0 or type(sample.quota_verified) is not bool:
        raise ValueError('invalid capacity or provenance')
    if sample.signal not in {'none', 'quota_exhausted', 'rate_limited', 'network_error', 'auth_error'}:
        raise ValueError('unknown adapter signal')
    result = {'account': sample.account, 'model': sample.model, 'state': 'available',
              'reason': 'within_known_limits', 'quota': 'verified' if sample.quota_verified
              and sample.remaining_quota is not None else 'unknown',
              'context': 'estimated' if sample.context_limit else 'unknown',
              'dispatch': True, 'handoff': False}
    def stop(state, reason):
        return dict(result, state=state, reason=reason, dispatch=False, handoff=True)
    if sample.signal == 'quota_exhausted':
        return stop('exhausted', 'provider_quota_exhausted')
    if sample.signal != 'none':
        return stop('unavailable', sample.signal)
    if sample.quota_verified and sample.remaining_quota is not None:
        if sample.remaining_quota == 0:
            return stop('exhausted', 'verified_zero_quota')
        if sample.request_quota > sample.remaining_quota:
            return stop('handoff', 'request_exceeds_quota')
    if sample.context_limit is None:
        return stop('handoff', 'context_capacity_unknown')
    if result['quota'] == 'unknown':
        result.update(state='warning', reason='quota_unknown')
    if sample.context_limit is not None:
        ratio = (sample.input_tokens + sample.output_reserve) / sample.context_limit
        if ratio >= stop_ratio:
            return stop('handoff', 'context_reserve_threshold')
        if ratio >= warning_ratio:
            result.update(state='warning', reason='context_warning')
    return result


def choose_thinking(requested, verified_levels):
    """Only exact model-specific supported values; never silently downgrade."""
    levels = {'default', 'off', 'low', 'medium', 'high', 'xhigh', 'max'}
    if (not isinstance(verified_levels, (list, tuple, set, frozenset))
            or any(not isinstance(v, str) or v not in levels for v in verified_levels)
            or not isinstance(requested, str) or requested not in levels
            or requested not in verified_levels):
        raise ValueError('thinking level not verified for this model')
    return requested
