// Only accept the local aggregate schema emitted by benefits.evaluation.export_report.
const policies = ['recommendation', 'split', 'calibration', 'continuation', 'recovery'] as const;
const checks = ['sample', 'complete', 'cost', 'latency', 'quality', 'cache', 'budget'] as const;
const phases = ['split', 'handoff', 'reload', 'retry', 'rework', 'review', 'tool'] as const;
const counts = ['tasks', 'calls', 'accepted', 'reviewed', 'elapsed_ms', 'unknown_bills', 'incomplete_tasks'] as const;
const tokens = ['inputs', 'outputs', 'cached', 'uncached'] as const;
const rates = ['first_pass', 'quality', 'rework_rate', 'expensive_simple', 'hit_rate'] as const;
const prices = ['actual', 'estimate', 'per_accepted', 'failed_spend', 'known_billed'] as const;
const outcomes = ['accepted', 'rejected', 'pending', 'failed', 'cancelled'];
const causes = ['connection', 'timeout', 'tool', 'quota', 'revoked', 'capability', 'cancelled', 'rate_limit', 'unknown'];
type Money = string | null;
type Score = Record<typeof counts[number], number> & Record<typeof tokens[number] | typeof rates[number], number | null>
  & Record<typeof prices[number], Money> & {
    phases: Record<typeof phases[number], Money>;
    failures: Record<string, number>;
    outcomes: Record<string, number>;
    mean_ms: number;
  };
export type ShadowReport = {
  schema: 1; mode: 'shadow'; policy: typeof policies[number]; kind: string; currency: string;
  before: Score; after: Score; extra_uncached: number | null;
  checks: Record<typeof checks[number], boolean>; eligible: boolean;
  evaluation: { tasks: number; budget: Money; spent: Money; unsettled?: number; known_billed?: Money };
  targets: { max_mean_ms: number; min_quality: number; min_first_pass: number; min_hit_rate: number; min_tasks: number };
};
export const maxReportSize = 64 * 1024;
const natural = (v: number) => Number.isSafeInteger(v) && v >= 0;
const amount = (v: Money) => v === null || (typeof v === 'string' && /^\d{1,64}(\.\d{1,64})?$/.test(v));
const ratio = (v: number) => Number.isFinite(v) && v >= 0 && v <= 1;
const only = (o: object, keys: readonly string[]) => o && typeof o === 'object' && !Array.isArray(o)
  && Object.keys(o).every(k => keys.includes(k));
const tally = (o: Record<string, number>, keys: string[]) => only(o, keys) && Object.values(o).every(natural);

function validScore(s: Score) {
  return only(s, [...counts, ...tokens, ...rates, ...prices, 'phases', 'failures', 'outcomes', 'mean_ms'])
    && counts.every(k => natural(s[k])) && s.tasks > 0 && s.accepted <= s.reviewed && s.reviewed <= s.tasks
    && tokens.every(k => s[k] === null || natural(s[k]))
    && rates.every(k => s[k] === null || ratio(s[k]))
    && prices.every(k => amount(s[k]))
    && (s.accepted > 0 && s.actual !== null ? s.per_accepted !== null : s.per_accepted === null)
    && Number.isFinite(s.mean_ms) && s.mean_ms >= 0
    && only(s.phases, phases) && phases.every(k => amount(s.phases[k]))
    && tally(s.failures, causes) && tally(s.outcomes, outcomes);
}

// An exported amount has up to 64 digits on each side of the decimal point.
function withinBudget(spent: Money, budget: Money) {
  const fixed = (amount: string) => {
    const [whole, fraction = ''] = amount.split('.');
    return whole.padStart(64, '0') + fraction.padEnd(64, '0');
  };
  return spent !== null && budget !== null && fixed(spent) <= fixed(budget);
}

export function readShadowReport(text: string): ShadowReport {
  if (text.length > maxReportSize) throw Error('size');
  const r = JSON.parse(text) as ShadowReport;
  if (!only(r, ['schema', 'mode', 'policy', 'kind', 'currency', 'before', 'after', 'checks', 'eligible',
                'evaluation', 'targets', 'extra_uncached'])
      || r.schema !== 1 || r.mode !== 'shadow' || !policies.includes(r.policy)
      || typeof r.kind !== 'string' || !/^[\p{L}\p{N}_./:+-]{1,128}$/u.test(r.kind)
      || typeof r.currency !== 'string' || !/^[A-Z]{3}$/.test(r.currency)
      || !validScore(r.before) || !validScore(r.after) || r.before.tasks !== r.after.tasks
      || !only(r.checks, checks) || !checks.every(k => typeof r.checks[k] === 'boolean')
      || r.eligible !== checks.every(k => r.checks[k])
      || (r.extra_uncached !== null && !natural(r.extra_uncached))
      || !only(r.evaluation, ['tasks', 'budget', 'spent', 'unsettled', 'known_billed']) || !natural(r.evaluation.tasks)
      || !amount(r.evaluation.budget) || !amount(r.evaluation.spent)
      || r.checks.budget !== withinBudget(r.evaluation.spent, r.evaluation.budget)
      || (r.evaluation.unsettled !== undefined && (!natural(r.evaluation.unsettled)
        || r.evaluation.unsettled < 1 || r.evaluation.unsettled > r.evaluation.tasks
        || r.evaluation.spent !== null || r.evaluation.known_billed === undefined))
      || (r.evaluation.known_billed !== undefined && (!amount(r.evaluation.known_billed)
        || r.evaluation.unsettled === undefined))
      || !only(r.targets, ['max_mean_ms', 'min_tasks', 'min_quality', 'min_first_pass', 'min_hit_rate'])
      || !natural(r.targets.max_mean_ms) || !natural(r.targets.min_tasks) || r.targets.min_tasks < 3
      || r.checks.sample !== (r.before.tasks >= r.targets.min_tasks)
      || ![r.targets.min_quality, r.targets.min_first_pass, r.targets.min_hit_rate].every(ratio)) {
    throw Error('schema');
  }
  return r;
}

export function reportRows(report: ShadowReport, english: boolean) {
  const label = (zh: string, en: string) => english ? en : zh;
  const missing = label('未知', 'Unknown');
  const rate = (n: number | null) => n === null ? missing : (100 * n).toFixed(1) + '%';
  const list = (counts: Record<string, number>) =>
    Object.entries(counts).map(([k, v]) => k + ' × ' + v).join(' · ') || '—';
  const row = (zh: string, en: string, value: (s: Score) => number | string | null) =>
    [label(zh, en), ...[report.before, report.after].map(s => String(value(s) ?? missing))];
  return [
    row('每个通过任务的实账', 'Billed cost per accepted task', s =>
      s.accepted === 0 ? label('不可计算', 'Not computable') : s.per_accepted),
    row('任务数 / 通过数', 'Tasks / accepted', s => s.tasks + ' / ' + s.accepted),
    row('实账总额', 'Total billed', s => s.actual),
    row('已知实账 / 缺账调用数', 'Known spend / missing bills', s => s.known_billed + ' / ' + s.unknown_bills),
    row('价格表估算', 'Price estimate', s => s.estimate),
    row('失败支出', 'Failed spend', s => s.failed_spend),
    row('整单通过率', 'Acceptance rate', s => rate(s.quality)),
    row('首次通过率', 'First-pass rate', s => rate(s.first_pass)),
    row('返工率', 'Rework rate', s => rate(s.rework_rate)),
    row('总耗时 / 平均耗时 (ms)', 'Total / mean (ms)', s => s.elapsed_ms + ' / ' + s.mean_ms.toFixed(1)),
    row('输入 / 输出 Token', 'Input / output tokens', s => (s.inputs ?? missing) + ' / ' + (s.outputs ?? missing)),
    row('缓存命中率', 'Cache hit rate', s => rate(s.hit_rate)),
    row('命中 / 未命中 Token', 'Cached / uncached tokens', s => (s.cached ?? missing) + ' / ' + (s.uncached ?? missing)),
    row('简单任务用高价型号占比', 'Expensive model on simple tasks', s => rate(s.expensive_simple)),
    row('拆分费用', 'Split cost', s => s.phases.split),
    row('交接费用', 'Handoff cost', s => s.phases.handoff),
    row('切换后重载费用', 'Switch reload cost', s => s.phases.reload),
    row('重试费用', 'Retry cost', s => s.phases.retry),
    row('返工费用', 'Rework cost', s => s.phases.rework),
    row('复核费用', 'Review cost', s => s.phases.review),
    row('工具初始化费用', 'Tool setup cost', s => s.phases.tool),
    row('任务结论', 'Outcomes', s => list(s.outcomes)),
    row('调用故障', 'Call failures', s => list(s.failures)),
  ];
}
